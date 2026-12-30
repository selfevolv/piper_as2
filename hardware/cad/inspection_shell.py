"""Removable shell and service hatch on the 12 Ah inspection carrier."""

from math import sqrt

import cadquery as cq

from four_rails import SHIFT
from geometry import INK, box, cross, hammer_nut, screw

ICE, STEEL = (0.64, 0.71, 0.76), (0.42, 0.47, 0.5)
SIDE, WALL, SPLIT = 117, 2.8, -89
REAR = (-212, -102)


def blank(t, nose_x, *, width, roof):
    """Roll the same shoulder around the full fairing before making the joints."""
    w = width - t
    path = [
        (-302 + t, -5),
        (-302 + t, 96 - t),
        (-211, roof - t),
        (-107, roof - t),
        (-49, 50 - t),
        (nose_x - t, 50 - t),
        (nose_x - t, -5),
    ]
    body = cq.Workplane("XZ", origin=(0, w, 0)).polyline(path).close().extrude(2 * w)
    for (x, z), r in zip(path[1:-1], (12 - t, 35 - t, 23 - t, 26 + t, 12 - t)):
        body = body.edges(cq.NearestToPointSelector((x, 0, z))).fillet(r)
    return body.edges("|X and >Z").fillet(11 - t)


def panels(nose_x, *, width, roof):
    skin = blank(0, nose_x, width=width, roof=roof).cut(blank(WALL, nose_x, width=width, roof=roof))
    # The lower cut follows the Orin cable exits and rises above the neck.
    outline = [
        (-305, 21),
        (-285, 12.5),
        (-102, 12.5),
        (-69, 3),
        (59, 3),
        (nose_x, 29),
        (134, 29),
        (134, 150),
        (-305, 150),
    ]
    trim = cq.Workplane("XZ", origin=(0, 130, 0)).polyline(outline).close().extrude(260)
    for pos in outline[1:5]:
        trim = trim.edges(cq.NearestToPointSelector((pos[0], 0, pos[1]))).fillet(28)
    skin = skin.intersect(trim)
    # Open centre stays clear of the folded arm, pump outlet and top grille.
    skin = skin.cut(box((408, 108, 170), (-126, 0, 70), 15))
    skin = skin.cut(box((24, 167, 170), (-305, 0, 70), 5))
    tail = skin.intersect(box((240, 130, 160), (SPLIT - 120.6, -65, 75)))
    nose = skin.intersect(box((240, 250, 160), (SPLIT + 120.6, 0, 75)))
    # Real apertures in the return, not a grille texture.
    for j in range(5):
        slot = (
            cq.Workplane("XZ", origin=(-282 + j * 7, 6 - width, 64 + j * 1.2))
            .slot2D(23 + j * 2, 3.2, 107)
            .extrude(10)
        )
        tail = tail.cut(slot)
    # Feet on the outboard lands of the deck resist front overhang.
    for side in (-1, 1):
        nose = nose.union(box((16, 7, 10), (25, side * 78, 42.5), 2))
    return tail, nose


def hex_bar(x, y, z, flats, height):
    return cq.Workplane("XZ", origin=(x, -y, z)).polygon(6, 2 * flats / sqrt(3)).extrude(height)


def dome(t):
    # A raised port only where the existing XT60 and balance lead protrude.
    profiles = []
    ends = [(116.5, 76, 64, 14), (129, 63, 56, 11)]
    for y, w, h, r in ends:
        p = cq.Workplane("XZ", origin=(-157.5, t - y, 74)).rect(w - 2 * r, h - 2 * r)
        profiles.append(p.wires().toPending().offset2D(r - t).val())
    return cq.Workplane(obj=cq.Solid.makeLoft(profiles, ruled=True))


def access(right):
    w, h = (98, 68)
    window = box((67, 16, h - 11), (-157.5, -115, 74)).edges("|Y").fillet(10)
    usb = box((14, 16, 22), (-233.4, -115, 63.5)).edges("|Y").fillet(4)
    seat = box((w + 7, 3, h + 7), (-157.5, -113.5, 74)).edges("|Y").fillet(14)
    recess = box((w + 1.2, 6, h + 1.2), (-157.5, -117, 74)).edges("|Y").fillet(11.6)
    right = right.union(seat).cut(recess).cut(window).cut(usb)
    lid = box((w, 3, h), (-157.5, -115.5, 74)).edges("|Y").fillet(11)
    outer = dome(0).edges("<Y").fillet(5)
    lid = lid.edges("<Y").fillet(0.55).union(outer).cut(dome(WALL))
    # Cable exit on the underside of the lip. Mating plug is not modelled.
    lid = lid.cut(box((23, 18, 28), (-161, -123, 38), 2))
    for x in (-199.5, -115.5):
        # Load from above before mounting the right side. The nut cannot pull
        # through either face, and flats in the pocket prevent rotation.
        boss = box((10, 6, 14), (x, -110, 74))
        pocket = box((5.8, 2.7, 12), (x, -110.45, 76.8))
        hole = cross(x, -119, 74, 1.7, 13)
        right = right.union(boss).cut(pocket).cut(hole)
        lid = lid.cut(hole)
        nut = hex_bar(x, 109.4, 74, 5.5, 2.4).rotate((x, 0, 74), (x, 1, 74), 30)
        nut = nut.cut(cross(x, -113, 74, 1.5, 5))
        head = cross(x, -118.7, 74, 2.85, 1.7).edges("<Y").fillet(1.2)
        bolt = head.cut(hex_bar(x, 117.6, 74, 2, 2)).union(cross(x, -117, 74, 1.5, 8))
        yield f"hatch_nut_{-x}", nut, STEEL
        yield f"hatch_M3_{-x}", bolt, INK
    yield "hatch", lid, ICE
    return right


def mounts(panel, tag, axes, side, *, extent):
    """Boss bears on the beam, metal T-nut takes the thread. No tapping of plastic."""
    for x in axes:
        # Narrow neck in the 12 mm slot between the two existing enclosures.
        width = 10 if x == -212 else 15
        lip = extent - 3
        land = box((width, lip - 86, 16), (x, -(lip + 86) / 2, 22.5)).edges("|Y").fillet(2)
        land = land.union(cross(x, 1 - extent, 22.5, 8, 9))
        panel = panel.union(land if side < 0 else land.mirror("XZ"))
        panel = panel.cut(cross(x, side * 82, 22.5, 2.8, side * 37))
        panel = panel.cut(cross(x, side * (extent - 7), 22.5, 5.65, side * 10))

        def place(part, y):
            return part.rotate((0, 0, 0), (1, 0, 0), -90 * side).translate((x, side * y, 22.5))

        # Hold the end of the screw at |Y|=81 for both wall positions.
        washer = cq.Workplane().circle(5).circle(2.7).extrude(1)
        yield f"{tag}_washer_{-x}", place(washer, extent - 7), STEEL
        yield f"{tag}_bolt_{-x}", place(screw(extent - 87), extent - 6), INK
        yield f"{tag}_nut_{-x}", place(hammer_nut(), 84.4), STEEL
    return panel


def _rear_panels(tail, extent):
    # The access hardware is drawn relative to the original right-side plane.
    dy = SIDE - extent
    right = yield from access(tail.translate((0, -dy, 0)))
    right = right.translate((0, dy, 0))
    for part, key, side in [(right, "rear_R", -1), (tail.mirror("XZ"), "rear_L", 1)]:
        part = yield from mounts(part, key, REAR, side, extent=extent)
        yield key, part, ICE


def compact_parts():
    """12 Ah fairing on the forward carrier. Keep the same mounting datums."""
    extent, shift = 112, SHIFT
    tail, nose = panels(nose_x=135 - shift, width=extent, roof=118)
    for name, part, color in _rear_panels(tail, extent):
        dy = SIDE - extent if name.startswith("hatch") else 0
        yield "skin_" + name, part.translate((shift, dy, 0)), color
    nose = nose.translate((shift, 0, 0))
    for tag, side in (("R", -1), ("L", 1)):
        nose = yield from mounts(nose, "skin_nose_" + tag, (60, 74), side, extent=extent)
    yield "skin_nose", nose, ICE
