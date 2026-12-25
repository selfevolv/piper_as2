"""Local simulated controls and sample data. Never opens a robot connection."""
import numpy as np


class SimulatedSport:
    names = {0: "PASSIVE", 1: "STAND_DOWN", 2: "STAND_UP", 3: "NORMAL_WALK",
             4: "SPORT_MODE", 5: "CLIMB_MODE", 13: "BASE_HEIGHT", 14: "POSE", 15: "EULER",
             23: "SIT"}
    modes = {"Damp": 0, "StandDown": 1, "StandUp": 2, "BalanceStand": 3,
             "RecoveryStand": 3, "BodyHeight": 13, "BodyPosition": 14, "Euler": 15}

    def __init__(self):
        self.mode, self.speed = 1, 0

    def SetTimeout(self, seconds):
        pass

    def Sit(self, enter):
        self.mode = 23 if enter else 3
        return 0

    def GetState(self, result):
        result.update(fsm_name=self.names[self.mode], fsm_id=self.mode, process_state=0,
                      speed_level=self.speed)
        return 0

    def __getattr__(self, method):
        if method not in self.modes and method not in {"SwitchGait", "SpeedLevel", "Move", "StopMove"}:
            raise AttributeError(method)

        def simulate(*args):
            if method in self.modes:
                self.mode = self.modes[method]
            elif method == "SwitchGait":
                self.mode = 3 + args[0]
            elif method == "SpeedLevel":
                self.speed = args[0]
            return 0

        return simulate


def sample_cloud():
    # Floor, two walls and stairs in metres, sampled as XYZ triples.
    faces = []

    def face(x, y, z):
        faces.append(np.stack(np.broadcast_arrays(x, y, z), axis=-1).reshape(-1, 3))

    axis = np.arange(-4, 4, .06)
    height = np.arange(0, 2.8, .06)
    face(axis[:, None], axis, -.1)
    face(-4, axis[:, None], height)
    face(axis[:, None], -4, height)
    for step in range(7):
        x = 1.7 - .5 * step
        z = .25 * (step + 1)
        y = np.arange(-1.5, .5, .04)[:, None]
        face(np.arange(x - .5, x, .04), y, z)
        face(x, y, np.arange(z - .25, z, .04))
        face(np.arange(x - .5, x, .04)[:, None], .5, np.arange(0, z, .04))
    return np.concatenate(faces).astype("<f4").tobytes()
