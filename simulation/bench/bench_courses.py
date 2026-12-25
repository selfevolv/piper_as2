"""Physical fixtures for FAST-LIO2 surveys. Never convert these walls into navigation grids."""
from contextlib import redirect_stdout
import hashlib
import json
import os
from pathlib import Path

from shared.lio_map import revision
from as2_localization.runtime import services

WIDTHS = {"T08": 1.6, "T08-medium": 1.35, "T08-narrow": 1.15}


class Course:
    def __init__(self, key):
        self.key = key
        self.boxes = [(-1.6, -1.6, 6.6, -1.5), (-1.6, 4., 6.6, 4.1),
                      (-1.6, -1.6, -1.5, 4.1), (6.5, -1.6, 6.6, 4.1)]
        if key in ("T09", "T10"):
            self.boxes.append((-1.5, 1.8, 6.5, 4.))
            self.survey = [(4.5, 0.)]
        elif key in WIDTHS:
            half = WIDTHS[key]/2
            self.boxes += [(1.5, -1.5, 3., -half), (1.5, half, 3., 4.)]
            self.survey = [(4.5, 0.)]
        else:
            self.boxes += [(-1.5, 1., 1.5, 4.), (3.5, -1.5, 6.5, 1.5)]
            self.survey = [(2.5, 0.), (2.5, 2.5)]
            if key == "T07":
                self.boxes.append((1.5, 3.5, 6.5, 4.))
                self.survey.append((5., 2.5))
            else:
                self.boxes.append((3.5, 1.5, 6.5, 4.))
        self.version = hashlib.sha256(json.dumps(self.boxes).encode()).hexdigest()
        self.goal = [*self.survey[-1], None]

    def fits(self, point, half_width):
        x, y = point
        return all(x+half_width < a or x-half_width > c or y+half_width < b or y-half_width > d
                   for a, b, c, d in self.boxes)

    def surface(self, point):
        return 0., (0., 0.)


def survey(course, via=None, fresh=None):
    from as2_localization.mission import Mission, compatible_map
    from as2_localization.tracking import configure

    class BatchSurvey(Mission):
        def advance(self, drive):
            super().advance(drive)
            if self.survey_paused:
                raise RuntimeError("FAST-LIO2 survey blocked before map completion")

    from as2_localization.arena_scene import SCENE
    version = course.version if course is not None else SCENE
    key = version + "-fastlio128"
    if os.getenv("AS2_SIM_BASE") == "unitree":
        key += "-unitree-level"
    if os.getenv("AS2_SAM_SURVEY") == "1":
        key += "-sam-manager"
    elif os.getenv("AS2_RTAB_SURVEY") == "1":
        key += "-rtab-native-icp"
    if via:
        key += "-" + hashlib.sha256(json.dumps(via).encode()).hexdigest()[:16]
    folder = fresh or Path.cwd()/"courses"/key
    folder.mkdir(parents=True, exist_ok=True)
    if fresh or not compatible_map(folder, version):
        node = BatchSurvey("rebuild", folder, course)
        if via:
            node.survey = [*via, *via[-2::-1], (0., 0.)]
        with services(node, folder, configure) as children, open(os.devnull, "w") as sink:
            with redirect_stdout(sink):
                node.loop(children, None, True, [])
                if not fresh:
                    node.handoff = None
    if not compatible_map(folder, version, revision(folder)):
        raise RuntimeError("Incomplete course survey")
    if fresh:
        return folder, node.plant, node.handoff
    return folder
