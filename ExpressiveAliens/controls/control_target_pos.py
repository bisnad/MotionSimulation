#!/usr/bin/env python3
"""Port of control_target_pos.maxpat (PyQt5 + python-osc).

[flonum L] -> [pak 0.1 0.1] (left hot, right cold)
[flonum R] -> [pak] right inlet
[pak] -> [/target/position $1 $2] -> [s sendOsc] -> [r sendOsc] -> [udpsend 127.0.0.1 9005]
"""
import sys
from PyQt5.QtCore import Qt, pyqtSignal, QPoint
from PyQt5.QtGui import QFontMetrics
from PyQt5.QtWidgets import (QApplication, QWidget, QLineEdit, QStyle,
                             QStyleOptionFrame)
from pythonosc.udp_client import SimpleUDPClient

OSC_HOST = "127.0.0.1"
OSC_PORT = 9005
OSC_ADDRESS = "/target/position"
MAX_DECIMALS = 6          # flonum format 6 -> up to 6 decimals


class Bus:
    """Minimal [s]/[r] replacement."""
    def __init__(self):
        self._receivers = {}

    def receive(self, name, callback):
        self._receivers.setdefault(name, []).append(callback)

    def send(self, name, *msg):
        for cb in self._receivers.get(name, []):
            cb(*msg)


class Pack:
    """Max [pack a b ...]: only inlet 0 is hot; the others store values."""
    hot_inlets = {0}

    def __init__(self, *initial, out):
        self.values = [float(v) for v in initial]
        self.out = out

    def inlet(self, index, value):
        self.values[index] = float(value)
        if index in self.hot_inlets:
            self.out(list(self.values))


class Pak(Pack):
    """Max [pak a b ...]: every inlet is hot."""
    def __init__(self, *initial, out):
        super().__init__(*initial, out=out)
        self.hot_inlets = set(range(len(self.values)))


def make_packer(box_text, out):
    """Build a Pack/Pak from the Max box text, e.g. 'pak 0.1 0.1'."""
    name, *args = box_text.split()
    cls = {"pack": Pack, "pak": Pak}[name]
    return cls(*[float(a) for a in args], out=out)


class FlonumBox(QLineEdit):
    """Max-style [flonum].

    - Click + drag up/down changes the value.
    - The digit under the mouse at click time sets the step size:
      left = large steps, right = small steps. Right of the last digit
      gives the finest step (10**-MAX_DECIMALS).
    - Shift = 10x larger steps, Ctrl (Cmd on macOS) = 10x finer steps.
    - Click without dragging enters text edit mode (Enter commits,
      Esc cancels).
    """
    valueChanged = pyqtSignal(float)

    def __init__(self, parent=None, value=0.0):
        super().__init__(parent)
        self._value = float(value)
        self._dragging = False
        self._moved = False
        self._press_y = 0
        self._start_value = 0.0
        self._step = 1.0
        self.setReadOnly(True)
        self.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.setCursor(Qt.SizeVerCursor)
        self.setContextMenuPolicy(Qt.NoContextMenu)
        self.returnPressed.connect(self._commit_edit)
        self._refresh_text()

    # ---- value handling ----
    def value(self):
        return self._value

    def setValue(self, v, emit=True):
        v = round(float(v), MAX_DECIMALS)
        if v == 0.0:
            v = 0.0                      # avoid "-0"
        changed = v != self._value
        self._value = v
        self._refresh_text()
        if emit and changed:
            self.valueChanged.emit(self._value)

    def _format(self, v):
        s = f"{v:.{MAX_DECIMALS}f}".rstrip("0")
        if s.endswith("."):
            s += "0"
        return s

    def _refresh_text(self):
        self.setText(self._format(self._value))
        self.setCursorPosition(0)

    # ---- step size from click position ----
    def _text_origin_x(self):
        opt = QStyleOptionFrame()
        self.initStyleOption(opt)
        rect = self.style().subElementRect(QStyle.SE_LineEditContents, opt, self)
        return rect.left() + self.textMargins().left() + 2   # Qt's internal 2 px margin

    def _step_for_x(self, x):
        text = self.text()
        fm = QFontMetrics(self.font())
        x0 = self._text_origin_x()
        dot = text.find(".")
        if dot < 0:
            dot = len(text)
        first_digit = 1 if text.startswith("-") else 0

        if x >= x0 + fm.horizontalAdvance(text):
            return 10.0 ** -MAX_DECIMALS          # right of last digit
        idx = first_digit
        for i in range(len(text)):
            if x < x0 + fm.horizontalAdvance(text[:i + 1]):
                idx = i
                break
        idx = max(idx, first_digit)
        if idx < dot:
            place = dot - 1 - idx
        elif idx == dot:
            place = 0
        else:
            place = -(idx - dot)
        return 10.0 ** place

    # ---- mouse handling ----
    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        if not self.isReadOnly():                 # already editing text
            super().mousePressEvent(e)
            return
        self._dragging = True
        self._moved = False
        self._press_y = e.globalPos().y()
        self._start_value = self._value
        self._step = self._step_for_x(e.pos().x())

    def mouseMoveEvent(self, e):
        if not self._dragging:
            if not self.isReadOnly():
                super().mouseMoveEvent(e)
            return
        dy = self._press_y - e.globalPos().y()    # up = positive
        if dy != 0:
            self._moved = True
        mods = e.modifiers()
        step = self._step
        if mods & Qt.ShiftModifier:
            step *= 10.0
        if mods & Qt.ControlModifier:
            step *= 0.1
        self.setValue(self._start_value + dy * step)

    def mouseReleaseEvent(self, e):
        if not self._dragging:
            if not self.isReadOnly():
                super().mouseReleaseEvent(e)
            return
        self._dragging = False
        if not self._moved:
            self._begin_edit()

    def mouseDoubleClickEvent(self, e):
        if self.isReadOnly():
            self._begin_edit()
        else:
            super().mouseDoubleClickEvent(e)

    # ---- text edit mode ----
    def _begin_edit(self):
        self.setReadOnly(False)
        self.setCursor(Qt.IBeamCursor)
        self.setFocus()
        self.selectAll()

    def _end_edit(self):
        self.setReadOnly(True)
        self.setCursor(Qt.SizeVerCursor)
        self.deselect()
        self.clearFocus()

    def _commit_edit(self):
        try:
            v = float(self.text().replace(",", "."))
        except ValueError:
            v = self._value
        self._end_edit()
        self.setValue(v)
        self._refresh_text()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape and not self.isReadOnly():
            self._end_edit()
            self._refresh_text()
            return
        super().keyPressEvent(e)

    def focusOutEvent(self, e):
        if not self.isReadOnly():
            self._commit_edit()
        super().focusOutEvent(e)


class ControlTargetPos(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("control_target_pos")
        self.resize(377, 215)

        # [r sendOsc] -> [udpsend 127.0.0.1 9005]
        self.client = SimpleUDPClient(OSC_HOST, OSC_PORT)
        self.bus = Bus()
        self.bus.receive("sendOsc", self.udpsend)

        # Use "pak ..." (any inlet sends) or "pack ..." (only left inlet sends)
        self.packer = make_packer("pak 0.1 0.1", out=self.message_box)

        # Number boxes (positions from patching_rect)
        self.flo_left = FlonumBox(self)    # obj-6
        self.flo_left.setGeometry(32, 17, 50, 22)
        self.flo_right = FlonumBox(self)   # obj-4
        self.flo_right.setGeometry(86, 17, 50, 22)
        self.flo_left.valueChanged.connect(lambda v: self.packer.inlet(0, v))
        self.flo_right.valueChanged.connect(lambda v: self.packer.inlet(1, v))

    def message_box(self, values):
        # "/target/position $1 $2" -> s sendOsc
        self.bus.send("sendOsc", OSC_ADDRESS, values[0], values[1])

    def udpsend(self, address, *args):
        self.client.send_message(address, list(args))
        print(f"OSC -> {OSC_HOST}:{OSC_PORT} {address} {list(args)}")


def main():
    app = QApplication(sys.argv)
    w = ControlTargetPos()
    w.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()