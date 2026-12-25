"""Open saddle study. All CAD coordinates in mm relative to rail_mid."""
import math
import sys

import cadquery as cq

import orin
from assembly import RAIL_MID, build
from expansion import box, expansion
from transport import AMBER, FOLDED, GRAPHITE, SLATE, YAW, preview

SEAT = (-RAIL_MID[0] - 5 * math.cos(YAW), -5 * math.sin(YAW), 40)
EDGE = (0.62, 0.68, 0.72)
RUBBER = (0.11, 0.13, 0.15)


def basket():
    # Rounded open rear tub. Wall and floor thickness 3 mm.
    outer = box((158, 286, 138), (-270, 0, 89), 30).edges("<Z").fillet(14)
    inner = box((152, 280, 144), (-270, 0, 95), 27).edges("<Z").fillet(11)
    yield "bin", outer.cut(inner), SLATE
    rim = box((158, 290, 6), (-270, 0, 161), 32)
    yield "rim", rim.cut(inner).edges(">Z").fillet(1), GRAPHITE
    yield "mat", box((130, 258, 3), (-270, 0, 24.5), 18), RUBBER


def cheek():
    # Follow the sloped nose with the inner pocket to retain a floor.
    guard = (cq.Workplane("XZ", origin=(0, 143, 0)).moveTo(-191, 20)
             .lineTo(118, 20).lineTo(164, 82).lineTo(164, 109)
             .threePointArc((148, 130), (100, 143))
             .lineTo(-88, 143).threePointArc((-148, 148), (-191, 163))
             .close().extrude(58).edges("|Y").fillet(10).edges("not |Y").fillet(5))
    pocket = (cq.Workplane("XZ", origin=(0, 140, 0))
              .polyline([(-186, 23), (116, 23), (160, 84), (160, 180), (-186, 180)])
              .close().extrude(52).edges("|Z").fillet(4))
    guard = guard.cut(pocket)
    for z in (66, 80, 94):
        vent = (cq.Workplane("XZ", origin=(0, 145, 0)).center(-20 + (z-80)*0.6, z)
                .slot2D(95, 7).extrude(8))
        guard = guard.cut(vent)
    return guard


def equipment():
    yield from basket()
    seat = box((142, 168, 8), (0, 0, 36), 9)
    holes = (cq.Workplane().rect(70, 70, forConstruction=True).vertices().circle(2.7)
             .extrude(10).rotate((0, 0, 0), (0, 0, 1), math.degrees(YAW))
             .translate((*SEAT[:2], 31)))
    yield "seat", seat.cut(holes), EDGE
    side = cheek()
    for name, sign in (("left", 1), ("right", -1)):
        foot = box((140, 16, 32), (0, sign*76, 16), 3)
        foot = foot.cut(box((106, 20, 22), (0, sign*76, 16), 4))
        yield name+"_footing", foot, GRAPHITE
        beam = box((408, 24, 16), (-100, sign*96, 12), 3)
        yield name+"_beam", beam, GRAPHITE
        yield name+"_guard", side if sign == 1 else side.mirror("XZ"), SLATE
        for i, x in enumerate((-134, 80)):
            latch = box((19, 6, 32), (x, sign*146, 50), 2)
            yield f"{name}_clip{i}", latch.edges("|Y").fillet(2), GRAPHITE
            yield f"{name}_tab{i}", box((13, 3, 18), (x, sign*150.5, 51), 1), AMBER
    for name, part, color in orin.dock():
        upright = part.rotate((0, 0, 0), (1, 0, 0), 90)
        yield "orin_"+name, upright.translate((-38, -104, 78)), color
    yield "network", box((45, 36, 65), (-156, -114, 55.5), 5), orin.DARK
    yield "converter", box((120, 44, 66), (-65, 114, 56), 6), AMBER
    yield "distribution", box((84, 40, 48), (46, 114, 47), 5), GRAPHITE


def mount(robot):
    access = box((45, 32, 110), (77, -114, 78))
    return expansion(robot, True, equipment=equipment(), stem="open_bay",
                     mount=SEAT, yaw=YAW, access=access)


GROUPS = {
    "AS2": {"机身与四足": "base_link|[FR][LR]_(hip|thigh|calf|foot)",
            "导轨": "rail_mid", "机头双目": "head_adapter|stereo|(left|right)_lens"},
    "PiPER": {"机械臂": "piper_(base_link|link[1-6])", "夹爪": "piper_(gripper_base|link[78])"},
    "承载结构": {"安装座": "seat", "纵梁与支座": "(left|right)_(beam|footing)"},
    "后部储物舱": {"箱体": "bin|rim", "底垫": "mat"},
    "侧舱": {"左右护板": "(left|right)_(guard|clip[01]|tab[01])",
              "左侧供电": "converter|distribution", "右侧计算与通信": "orin_.+|network"},
}


def balance():
    from three_bay_balance import study

    # Study masses for the two power modules, Orin, network and head camera.
    fixed = [(0.5, (-30, 114, 140)), (0.4, (-48, -114, 164)),
             (0.1, (-166, -114, 142)), (0.1, (230, 0, 157))]
    for name, part, _ in equipment():
        if name.startswith("orin_") or name in {"network", "converter", "distribution"}:
            continue
        density = 2.70 if name.endswith(("beam", "footing", "seat")) else 1.10
        body = part.val()
        point = (body.Center() + cq.Vector(*RAIL_MID)).toTuple()
        fixed.append((body.Volume() * density / 1e6, point))
    study(fixed, (0,), (-280, 0, 179))


if __name__ == "__main__":
    if "--balance" in sys.argv:
        balance()
    else:
        build("as2_open_bay", mount, arm_pose=FOLDED,
              viewer=lambda scene: preview(scene, GROUPS, (-0.65, -0.52, 0)))
