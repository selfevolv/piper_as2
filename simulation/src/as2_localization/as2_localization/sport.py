"""Local AS2 sport modes for manual planar control. No DDS or device SDK."""
import math


class SportModes:
    # The gait name drives the existing leg renderer, not a locomotion policy.
    GAITS = ("walk", "trot", "high")

    def __init__(self):
        self.gait = 0
        self.level = 1
        self.limits = None
        self.revision = 0

    def configure(self, cmd, allowed):
        # Echo the processed revision even on rejection. An unchanged state
        # distinguishes a refused switch from a missing frame.
        self.revision = cmd["revision"]
        if not allowed:
            return
        value = cmd["data"]
        if type(value) is not int:
            return
        if cmd["op"] == "SwitchGait" and value in (0, 1, 2):
            self.gait = value
        elif cmd["op"] == "SpeedLevel" and value in (0, 1):
            self.level = value
            self.limits = cmd["limits"]

    def state(self, down):
        return dict(fsm_id=1 if down else 3+self.gait, speed_level=self.level,
                    process_state=0, revision=self.revision, limits=self.limits)

    def move(self, velocity):
        # Keep the requested twist inside the selected range, without scaling
        # commands already within it. Preserve the translation direction.
        if self.limits is None:
            return tuple(velocity)
        vx, vy, yaw = velocity
        x, y, turn = self.limits
        norm = max(1., math.hypot(vx/x, vy/y))
        return vx/norm, vy/norm, max(-turn, min(turn, yaw))
