"""Solid primitives shared by the inspection assembly. CAD dimensions are in mm."""

from math import sqrt

import cadquery as cq

BEAM_Z = 22.5
TOP = BEAM_Z + 10
INK = (0.105, 0.135, 0.17)


def box(size, center, radius=0):
    body = cq.Workplane().box(*size)
    if radius:
        body = body.edges("|Z").fillet(radius)
    return body.translate(center)


def cross(x, y, z, r, length):
    return cq.Workplane("XZ", origin=(x, y, z)).circle(r).extrude(-length)


def up(x, y, z, r, length):
    return cq.Workplane(origin=(x, y, z)).circle(r).extrude(length)


def loom(points, radius):
    """Circular sweeps with tangent elbows along orthogonal segments."""
    pts = [cq.Vector(*p) for p in points]
    edges, start = [], pts[0]
    for a, b, c in zip(pts, pts[1:], pts[2:]):
        u, v = (a - b).normalized(), (c - b).normalized()
        r = min(14, 0.45 * (a - b).Length, 0.45 * (c - b).Length)
        p, q = b + u * r, b + v * r
        mid = b + (u + v) * (r * (1 - 2**-0.5))
        edges.extend([cq.Edge.makeLine(start, p), cq.Edge.makeThreePointArc(p, mid, q)])
        start = q
    edges.append(cq.Edge.makeLine(start, pts[-1]))
    path = cq.Wire.assembleEdges(edges)
    return cq.Workplane(cq.Plane(pts[0], normal=pts[1] - pts[0])).circle(radius).sweep(path)


def hammer_nut():
    # z=0 bears against the lip. Opposite rounded corners, estimated flank relief.
    body = (
        cq.Workplane()
        .moveTo(-3, -5)
        .lineTo(0.5, -5)
        .radiusArc((3, -2.5), -2.5)
        .lineTo(3, 5)
        .lineTo(-0.5, 5)
        .radiusArc((-3, 2.5), -2.5)
        .close()
        .extrude(-3)
    )
    relief = (
        cq.Workplane("YZ", origin=(-4, 0, 0))
        .polyline([(3, -3), (5, -1.7), (6, -1.7), (6, -4), (3, -4)])
        .close()
        .extrude(8)
    )
    neck = cq.Workplane().rect(6, 5.8).extrude(1.1).edges("|Z").fillet(0.6)
    # M5 nominal mating envelope, no helical threads or knurling.
    return (
        body.cut(relief)
        .cut(relief.mirror("XZ"))
        .union(neck)
        .cut(cq.Workplane().workplane(offset=-4).circle(2.5).extrude(6))
    )


def screw(length):
    head = (
        cq.Workplane()
        .circle(4.25)
        .extrude(5)
        .edges(">Z")
        .fillet(0.35)
        .faces(">Z")
        .workplane()
        .polygon(6, 8 / sqrt(3))
        .cutBlind(-2.5)
    )
    return head.union(cq.Workplane().circle(2.5).extrude(-length).edges("<Z").chamfer(0.3))


ALLOY = (0.49, 0.56, 0.60)
NUT_COLOR = (0.07, 0.52, 0.57)


def side_mount(shell, tray, x, pitch, prefix="", *, half_width=96):
    axis = BEAM_Z
    # Each side screw spans from the outer washer face to Y=81 (5 mm into the slot).
    reach = half_width + 1
    length = reach - 81
    for side in (-1, 1):
        for u in (x - pitch / 2, x + pitch / 2):
            tag = f"{u}_{side}"
            hole = cross(u, 85 if side == 1 else -reach, axis, 2.75, reach - 85)
            shell = shell.cut(hole)
            tray = tray.cut(hole)
            rot = -90 * side
            bolt = screw(length).rotate((0, 0, 0), (1, 0, 0), rot)
            nut = hammer_nut().rotate((0, 0, 0), (1, 0, 0), rot)
            y = side * (half_width + 0.5)
            ring = cross(u, y - 0.5, axis, 5, 1).cut(cross(u, y - 1, axis, 2.7, 2))
            yield prefix + "rail_bolt_" + tag, bolt.translate((u, side * reach, axis)), (0.12, 0.16, 0.19)
            yield prefix + "rail_ring_" + tag, ring, ALLOY
            yield prefix + "rail_nut_" + tag, nut.translate((u, side * 84.4, axis)), NUT_COLOR

    return shell, tray
