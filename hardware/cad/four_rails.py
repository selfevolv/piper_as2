"""Inspection carrier in the AS2 rail frame. Mounting dimensions are in mm."""

import cadquery as cq

from geometry import TOP, box, hammer_nut, screw
from mounts import BLACK, COVER_X, COVER_Y, ORIGINAL, SHOULDER, WASHER, layout

# The pod, fairing and arm share the same forward displacement from their drawing datums.
SHIFT = 24
CENTRE = 35
FLOOR = 4.5
COVER_WASHER = 0.5
LENGTH = ORIGINAL + FLOOR + COVER_WASHER
ORANGE = (0.85, 0.39, 0.09)
RAIL_HOLES = [(x, y) for x in (-60, 0, 60) for y in (-76, 76)]
PLATE_T = 5
FLANGE_X = 42
HOLES = [(FLANGE_X + x, y) for x in (-35, 35) for y in (-35, 35)]
ARM_X = 68 - FLANGE_X + SHIFT
DECK_X = ARM_X - FLANGE_X
ARM_HOLES = [(x + DECK_X, y) for x, y in HOLES]


def inner_rail():
    """Custom single T-slot section, local origin at underside on slot centreline."""
    start, end = -87, 99
    h = TOP - SHOULDER
    # Y=23..45 leaves 1 mm to the lid and ends at the shoulder radius.
    profile = (
        cq.Workplane("YZ", origin=(start, 0, 0))
        .polyline(
            [
                (-12, 0),
                (10, 0),
                (10, h),
                (3.1, h),
                (3.1, h - 1.6),
                (5.8, h - 1.6),
                (5.8, h - 6),
                (-5.8, h - 6),
                (-5.8, h - 1.6),
                (-3.1, h - 1.6),
                (-3.1, h),
                (-12, h),
            ]
        )
        .close()
        .extrude(end - start)
    )
    holes = [(x, COVER_Y - CENTRE) for x in COVER_X]
    bore = cq.Workplane().pushPoints(holes).circle(1.45).extrude(h)
    access = cq.Workplane(origin=(0, 0, FLOOR)).pushPoints(holes).circle(3.3).extrude(h - FLOOR)
    rail = profile.cut(bore).cut(access).translate((0, CENTRE, SHOULDER))
    # Relieve the inboard edge at the LAN boot, clear of the four cover screws.
    return rail.cut(box((24, 12, 20), (94, 21, 26), 2))


def inner_mounts():
    rail = inner_rail()
    washer = cq.Workplane().circle(3).circle(1.35).extrude(COVER_WASHER)
    head = (
        cq.Workplane()
        .circle(2.25)
        .extrude(2.5)
        .edges(">Z")
        .fillet(0.15)
        .faces(">Z")
        .workplane()
        .polygon(6, 2.31)
        .cutBlind(-1.1)
    )
    bolt = head.union(cq.Workplane().circle(1.25).extrude(-LENGTH))
    nut = hammer_nut()
    for tag, sign in (("L", 1), ("R", -1)):
        yield "inner_" + tag, rail if sign == 1 else rail.mirror("XZ"), ORANGE
        for i, x in enumerate(COVER_X):
            seat = SHOULDER + FLOOR
            yield f"fix_ring_{tag}_{i}", washer.translate((x, sign * COVER_Y, seat)), (0.55, 0.6, 0.66)
            yield f"fix_{tag}_{i}", bolt.translate((x, sign * COVER_Y, seat + COVER_WASHER)), BLACK
        # Slide in before installing the cover screws, which interrupt the slot.
        for i, (x, y) in enumerate(ARM_HOLES):
            if y * sign > 0:
                yield f"slider_{tag}_{i}", nut.translate((x, y, TOP - 1.6)), (0.24, 0.33, 0.4)


def plate():
    # Mirror the visible edge and windows. Leave the occluded centre solid.
    edge = [(-38, 0), (-89, 85), (68, 85), (96, 48)]
    outline = edge + [(x, -y) for x, y in reversed(edge[1:])]
    part = cq.Workplane().polyline(outline).close().extrude(PLATE_T).edges("|Z").fillet(5)
    windows = [
        [(-73, 64), (-36, 6), (-14, 41)],
        [(-51, 71), (-10, 48), (-5, 71)],
        [(4, 73), (1, 53), (51, 53)],
        [(23, 71), (69, 54), (53, 71)],
    ]
    for window in windows:
        tool = cq.Workplane().polyline(window).close().extrude(PLATE_T).edges("|Z").fillet(2.5)
        part = part.cut(tool).cut(tool.mirror("XZ"))
    return part.faces(">Z").workplane().pushPoints(RAIL_HOLES + HOLES).hole(5.5)


def mounted():
    # Open-ended window for the two jumper loops, between the M5 rows.
    deck = plate().translate((DECK_X, 0, TOP))
    yield "deck", deck.cut(box((40, 34, 10), (103, 9, TOP + 2.5), 4)), (0.24, 0.43, 0.62)
    ring = cq.Workplane().circle(5).circle(2.7).extrude(WASHER)
    nut = hammer_nut()
    for group, holes, length, count, height in (
        ("outer", [(x + DECK_X, y) for x, y in RAIL_HOLES], 12, 2, 0),
        ("arm", ARM_HOLES, 16, 2, 4),
    ):
        for i, (x, y) in enumerate(holes):
            seat = TOP + PLATE_T + height
            if group == "outer":
                yield f"outer_nut_{i}", nut.translate((x, y, TOP - 1.6)), ORANGE
            for j in range(count):
                yield f"{group}_ring_{i}_{j}", ring.translate((x, y, seat + j * WASHER)), (0.78, 0.8, 0.82)
            yield f"{group}_M5_{i}", screw(length).translate((x, y, seat + count * WASHER)), BLACK


def carrier():
    yield from layout()
    yield from inner_mounts()
    yield from mounted()
