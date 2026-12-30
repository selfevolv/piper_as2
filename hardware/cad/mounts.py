"""Factory rails, Orin cover, integral L seats and the two 350 mm beams."""

from math import sqrt

import cadquery as cq

from geometry import BEAM_Z, box, hammer_nut, screw

# Estimated cover, hole centres and fastener envelopes, in rail coordinates (mm).
RAIL = 76
PITCH = 82
FLOOR = WALL = 6
WASHER = 1
BEAM_LENGTH = 350
COVER_X = (-62, 75)
COVER_Y = 58.25 / 2
SHOULDER = 18
ORIGINAL = 20  # Assumed cover bolt length under the head.
STEEL = (0.18, 0.57, 0.59)
BLACK = (0.11, 0.14, 0.18)
DARK = (0.22, 0.29, 0.36)
ALLOY = (0.65, 0.73, 0.80)
AMBER = (0.99, 0.53, 0.13)


def rail_profile():
    """Approximate AS2 slot and slope, centred locally on the rail top."""
    section = [
        (-10, -12),
        (10, -18),
        (10, 0),
        (3, 0),
        (3, -2),
        (5, -2),
        (5, -5),
        (3, -7),
        (-3, -7),
        (-5, -5),
        (-5, -2),
        (-3, -2),
        (-3, 0),
        (-10, 0),
    ]
    return cq.Workplane("YZ", origin=(-70, 0, 0)).polyline(section).close().extrude(140)


def profile():
    """XH31 with the front end fixed at the bridge edge, X=80 mm."""
    length = BEAM_LENGTH
    plane = cq.Workplane("YZ", origin=(80 - length, 0, 0))
    beam = plane.rect(20, 20).extrude(length).edges("|X").fillet(1.5)
    d = 1.2 / sqrt(2)  # Each adjacent slot is half a web away from the diagonal.
    side = [(3.6, 11), (3.6, 9.5), (3.1, 9.5), (3.1, 8.4), (6, 8.4), (6, 6 + d), (3.7 - d, 3.7)]
    slot = plane.polyline(side + [(-y, z) for y, z in reversed(side)]).close().extrude(length)
    for a in range(0, 360, 90):
        beam = beam.cut(slot.rotate((0, 0, 0), (1, 0, 0), a))
    return beam.cut(plane.circle(2.5).extrude(length))


def factory():
    # Local rail axis y=0. Keep the end straps under the cover, clear of new angles.
    rail = rail_profile()
    for x in (-55, 0, 55):
        rail = rail.cut(cq.Workplane(origin=(x, 0, 0)).circle(4.8).extrude(-2))
    yield "rail", rail, DARK
    strap = (
        cq.Workplane("YZ", origin=(-4, 0, 0))
        .polyline([(-30, -5), (-21, -5), (-10, 0), (8, 0), (8, 3), (-10, 3), (-21, -2), (-30, -2)])
        .close()
        .extrude(8)
        .edges("|Z and >Y")
        .fillet(2)
        .cut(cq.Workplane().circle(2.2).extrude(4))
    )
    cap = (
        cq.Workplane(origin=(0, 0, 3))
        .circle(3.5)
        .extrude(4)
        .edges(">Z")
        .chamfer(0.3)
        .faces(">Z")
        .workplane()
        .polygon(6, 6 / sqrt(3))
        .cutBlind(-2)
    )
    for i, x in enumerate((-65, 65)):
        yield f"strap_{i}", strap.translate((x, 0, 0)), ALLOY
        yield f"cap_{i}", cap.translate((x, 0, 0)), BLACK


def cover():
    # Photo 5 suggests an ~8 mm rise. Absolute z relative to the rail is unknown.
    shell = box((190, 100, 20), (0, 0, SHOULDER - 10), 8).edges(">Z").fillet(5)
    notch = box((20, 62, 24), (94, 0, 8), 2)
    vents = cq.Workplane().pushPoints([(x, y) for y in (-49, 49) for x in range(8, 41, 8)])
    shell = shell.cut(notch).cut(vents.rect(4.5, 6).extrude(10).translate((0, 0, -4)))
    crown = box((166, 44, 8), (0, 0, SHOULDER + 4), 4).edges(">Z").fillet(2)
    points = [(x, y) for x in COVER_X for y in (-COVER_Y, COVER_Y)]
    bores = cq.Workplane(origin=(0, 0, SHOULDER)).pushPoints(points).circle(1.25).extrude(-ORIGINAL)
    return shell.union(crown).cut(bores)


def adapter():
    """Single billet, 102 x 26 x 32.5. Local y=0 is the common slot centre."""
    length = PITCH + 20  # 10 mm from each hole centre to the end
    wall = WALL
    seat = BEAM_Z - 10
    # Start the 45-degree underside at the outer edge of the 20 mm rail.
    part = (
        cq.Workplane("YZ", origin=(-length / 2, 0, 0))
        .polyline(
            [
                (-10, 0),
                (10, 0),
                (10 + wall, wall),
                (10 + wall, seat + 20),
                (10, seat + 20),
                (10, seat),
                (-10, seat),
            ]
        )
        .close()
        .extrude(length)
    )
    part = part.edges("|Y and >Z").fillet(3).edges("|Z and <Y").fillet(2)
    part = part.edges("|Z and >Y").fillet(1)
    points = [(x, 0) for x in (-PITCH / 2, PITCH / 2)]
    base = cq.Workplane(origin=(0, 0, seat)).pushPoints(points)
    part = part.cut(base.circle(2.75).extrude(-seat))
    counter = cq.Workplane(origin=(0, 0, seat)).pushPoints(points)
    part = part.cut(counter.circle(5.5).extrude(FLOOR - seat))
    side = cq.Workplane("XZ", origin=(0, 10 + wall, BEAM_Z))
    return part.cut(side.pushPoints(points).circle(2.75).extrude(wall))


def connection():
    yield from factory()
    yield "beam", profile().translate((0, 0, BEAM_Z)), ALLOY
    yield "angle_0", adapter(), STEEL
    nut = hammer_nut()
    washer = cq.Workplane().circle(5).circle(2.7).extrude(WASHER)
    bolt = screw(12)
    for j, x in enumerate((-PITCH / 2, PITCH / 2)):
        for axis, lip, thick in (("down", 2, FLOOR), ("side", 1.6, WALL)):
            stack = [
                ("nut", nut, -lip, AMBER),
                ("washer", washer, thick, DARK),
                ("bolt", bolt, thick + WASHER, BLACK),
            ]
            for name, part, z, color in stack:
                part = part.translate((x, 0, z))
                if axis == "side":
                    part = part.rotate((0, 0, 0), (1, 0, 0), -90).translate((0, 10, BEAM_Z))
                yield f"{axis}_{name}_0_{j}", part, color


def layout():
    yield "cover", cover(), (0.73, 0.76, 0.78)
    for name, part, color in connection():
        left = part.translate((0, RAIL, 0))
        yield "L_" + name, left, color
        yield "R_" + name, left.mirror("XZ"), color
