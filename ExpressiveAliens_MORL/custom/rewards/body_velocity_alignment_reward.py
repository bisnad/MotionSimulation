from custom.rewards.custom_reward import CustomReward
import numpy as np


class BodyVelocityAlignmentReward(CustomReward):
    def __init__(self, forward_axis=(0.0, 1.0, 0.0), speed_cap=1.5):
        super().__init__()
        self.misalignment_cost = 1.0
        self.speed_cap = float(speed_cap)
        self.forward_axis = np.array(forward_axis, dtype=np.float32)

    def calc_value(self):
        agent = self.env.agent
        pose = agent.body.get_pose()
        m = np.array(agent.physics.getMatrixFromQuaternion(pose[3:]), dtype=np.float32).reshape(3, 3)

        heading = (m @ self.forward_axis)[:2]       # forward axis projected onto the ground
        heading_norm = np.linalg.norm(heading)
        vel = np.array(agent.body.get_velocity()[:2], dtype=np.float32)
        speed = np.linalg.norm(vel)

        if heading_norm < 0.3 or speed < 1e-6:      # heading undefined (pointing up or down) or standing still
            self.value = 0.0
            return

        alignment = float(np.dot(heading / heading_norm, vel / speed))
        self.value = alignment * min(speed, self.speed_cap) * self.misalignment_cost