"""AS2 bracket concept in mm. Nut and screw envelopes have no thread geometry."""
import cadquery as cq

from assembly import BUILD
from expansion import box
from twin_beam import ALLOY, AMBER, DARK, LIFT, extrusion

LOWER = (-36, 36)
SIDE = (-48, 48)
AXIS = LIFT - 10
BLACK = (0.115, 0.15, 0.20)
LIMITER = 8  # Nominal metal sleeve length from the sheet to the washer.


def angle():
    # 2 mm sheet, 2 mm inside bend radius. Outer face is 12 mm off rail centre.
    part = (cq.Workplane("YZ", origin=(-65, 0, 0)).moveTo(-10, 0).lineTo(8, 0)
            .radiusArc((12, 4), -4).lineTo(12, 35).lineTo(10, 35).lineTo(10, 4)
            .radiusArc((8, 2), 2).lineTo(-10, 2).close().extrude(130))
    part = part.edges("|Y and >Z").fillet(5)
    part = part.cut(cq.Workplane().pushPoints([(x, 0) for x in LOWER]).circle(2.75).extrude(3))
    side = cq.Workplane("XZ", origin=(0, 13, AXIS))
    part = part.cut(side.pushPoints([(x, 0) for x in SIDE]).circle(2.75).extrude(4))
    # Leave the middle of the outer T-slot available for future sensors.
    return part.cut(side.slot2D(60, 11).extrude(4))


def pad():
    # Top counterbores retain the pad even with the beam removed.
    body = box((128, 17, 13), (0, -1, 8.5), 2)
    relief = cq.Workplane("XY", origin=(0, 0, 2)).pushPoints([(x, 0) for x in LOWER])
    counter = cq.Workplane("XY", origin=(0, 0, 2+LIMITER)).pushPoints([(x, 0) for x in LOWER])
    return body.cut(relief.circle(4.1).extrude(13)).cut(counter.circle(5.75).extrude(13-LIMITER))


def fastener(width, thickness, *, through_pad=False):
    # Local z=0 is the sheet face. Both screw tips reach the same depth.
    offset = LIMITER if through_pad else 0
    washer = cq.Workplane("XY", origin=(0, 0, offset)).circle(5).circle(2.7).extrude(1)
    bolt = cq.Workplane("XY", origin=(0, 0, -7)).circle(2.5).extrude(8)
    if through_pad:
        yield "sleeve", cq.Workplane().circle(4).circle(2.75).extrude(LIMITER), ALLOY
        # M5 x 16 button head envelope, 3 mm hex.
        bolt = bolt.faces(">Z").workplane().circle(2.5).extrude(offset)
        head = cq.Workplane("XY", origin=(0, 0, offset+1)).circle(4.75).extrude(2.75)
        head = head.edges(">Z").fillet(2).faces(">Z").workplane().polygon(6, 3.465).cutBlind(-1.5)
    else:
        head = cq.Workplane("XY", origin=(0, 0, 1)).circle(4.25).extrude(5)
        head = head.faces(">Z").workplane().polygon(6, 4.62).cutBlind(-3)
    nut = box((16, width, thickness), (0, 0, -4-thickness/2), 1)
    nut = nut.cut(cq.Workplane().circle(2.5).extrude(-9))
    yield "nut", nut, AMBER
    yield "washer", washer, ALLOY
    yield "bolt", bolt.union(head), DARK


def supports():
    beam = extrusion(drilled=False).translate((0, 0, AXIS))
    steel, spacer = angle(), pad()
    steel.val().exportStep(str(BUILD / "inspection_angle.step"))
    cq.exporters.export(spacer, str(BUILD / "inspection_spacer.stl"))
    pieces = [("beam", beam, DARK), ("steel", steel, ALLOY), ("spacer", spacer, BLACK)]
    for name, part, color in fastener(9.6, 2.8, through_pad=True):
        for i, x in enumerate(LOWER):
            pieces.append((f"down_{name}_{i}", part.translate((x, 0, 2)), color))
    for name, part, color in fastener(10, 3.5):
        lateral = part.rotate((0, 0, 0), (1, 0, 0), -90)
        for i, x in enumerate(SIDE):
            pieces.append((f"side_{name}_{i}", lateral.translate((x, 12, AXIS)), color))
    for name, part, color in pieces:
        left = part.translate((0, 76, 0))
        yield "rack_R_" + name, left.mirror("XZ"), color
        yield "rack_L_" + name, left, color
