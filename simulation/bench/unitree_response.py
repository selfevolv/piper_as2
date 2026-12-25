"""Isolated step-response measurement. No pose is fed back into the walk command."""
from time import monotonic
import numpy as np
from as2_localization.unitree_arena import UnitreeArena


def main():
    robot = UnitreeArena()
    try:
        robot.enable_lidar3d()
        for command in ((.5, 0., 0.), (-.35, 0., 0.), (0., .25, 0.), (0., -.25, 0.),
                        (0., 0., 1.), (0., 0., -1.)):
            for hold, ticks in ((command, 25), ((0., 0., 0.), 15)):
                values, elapsed = [], []
                for _ in range(ticks):
                    start = monotonic()
                    robot.step(hold)
                    elapsed.append((monotonic()-start)*1000)
                    values.append(robot.d.qvel.copy())
                print(hold, np.round(np.mean(values[-10:], axis=0), 4),
                      np.round(np.percentile(elapsed, [50, 99]), 1),
                      robot.packets, robot.contacts, len(robot.lidar3d.scan), flush=True)
    finally:
        robot.close()


if __name__ == "__main__":
    main()
