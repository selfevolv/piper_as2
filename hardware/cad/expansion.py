"""Packaging study in rail_mid (mm). All solids represent reserved space."""

import argparse
import xml.etree.ElementTree as ET

import cadquery as cq

from assembly import BUILD, HOLE_CENTER_X, RAIL_MID, attach, build

# Estimated head accessory seat in AS2 base_link, independent of the rails.
HEAD_SEAT = (230, 0, 133)

ORIN = (140, 122, 62)
HEADROOM = 22
UNDER = ORIN[2] + HEADROOM
TOP = UNDER + 8
FRAME = (0.39, 0.46, 0.53)
OPTICS = (0.10, 0.16, 0.21)
POWER = (0.95, 0.52, 0.12)
RADIO = (0.40, 0.36, 0.70)
COMPUTE = (0.10, 0.63, 0.53)


def box(size, center, radius=0):
    body = cq.Workplane().box(*size)
    if radius:
        body = body.edges("|Z").fillet(radius)
    return body.translate(center)


def layout(head_stereo):
    # Open at both ends. No load path through the computer housing.
    yield "orin_envelope", box(ORIN, (0, 0, ORIN[2] / 2), 6), COMPUTE
    for sign, side in ((1, "left"), (-1, "right")):
        wall = box((132, 14, UNDER), (0, sign * 76, UNDER / 2), 3)
        window = box((96, 20, UNDER - 26), (0, sign * 76, UNDER / 2))
        yield side + "_support", wall.cut(window.edges("|Y").fillet(10)), FRAME

    deck = box((144, 272, 8), (0, 0, TOP - 4), 10)
    if not head_stereo:
        deck = deck.union(box((36, 108, 8), (90, 0, TOP - 4)))
    yield "deck", deck, FRAME
    for sign, name, color in ((1, "power", POWER), (-1, "comms", RADIO)):
        y = sign * 110
        yield name, box((120, 48, 66), (0, y, UNDER - 33), 7), color
        yield name + "_cover", box((124, 52, 5), (0, y, UNDER - 2.5 - 66), 7), FRAME

    yield "antenna", box((58, 40, 28), (-36, -110, TOP + 14), 9), RADIO


def stereo(head_stereo):
    if head_stereo:
        yield "head_adapter", box((44, 48, 8), (0, 0, -4), 4), FRAME
    yield "stereo", box((30, 126, 32), (0, 0, 16), 5), OPTICS
    for sign, side in ((1, "left"), (-1, "right")):
        lens = cq.Workplane("YZ", origin=(15, sign * 46, 16)).circle(10).extrude(4)
        yield side + "_lens", lens, COMPUTE


def expansion(robot, head_stereo=False, *, equipment=None, stem=None,
              mount=(HOLE_CENTER_X, 0, TOP), yaw=0, access=None):
    stem = stem or ("expansion_head" if head_stereo else "expansion")
    parts = cq.Assembly(name="expansion_layout")
    # Front service envelope above the rising AS2 head, Z = 36..82.
    if access is None:
        access = box((82, 124, 46), (ORIN[0] / 2 + 41, 0, 59))
    ET.SubElement(robot, "link", name="stereo_mount")
    if head_stereo:
        x, y, z = HEAD_SEAT
        origin = (x, y, z + 8)
        attach(robot, "base_link", "stereo_mount", origin)
        offset = tuple(a - b for a, b in zip(origin, RAIL_MID))
    else:
        offset = (90, 0, TOP)
        attach(robot, "rail_mid", "stereo_mount", offset)

    def add(parent, item, shift):
        name, local, color = item
        solid = local.translate(shift)
        if not solid.val().isValid() or solid.val().intersect(access.val()).Volume() > 1e-6:
            raise ValueError(f"Invalid solid or obstruction in front of Orin: {name}")
        parts.add(solid, name=name, color=cq.Color(*color))
        filename = f"{stem}_{name}.stl"
        cq.exporters.export(local, str(BUILD / filename))
        link = ET.SubElement(robot, "link", name=name)
        attach(robot, parent, name, (0, 0, 0))
        visual = ET.SubElement(link, "visual")
        ET.SubElement(ET.SubElement(visual, "geometry"), "mesh",
                      filename=filename, scale="0.001 0.001 0.001")
        material = ET.SubElement(visual, "material", name=name + "_finish")
        ET.SubElement(material, "color", rgba=" ".join(map(str, (*color, 1))))
    for item in equipment if equipment is not None else layout(head_stereo):
        add("rail_mid", item, (0, 0, 0))
    for item in stereo(head_stereo):
        add("stereo_mount", item, offset)
    parts.export(str(BUILD / f"{stem}.step"))
    ET.SubElement(robot, "link", name="arm_mount")
    attach(robot, "rail_mid", "arm_mount", mount, yaw)
    return "arm_mount"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--head-stereo", action="store_true", help="Place stereo on AS2 head")
    if parser.parse_args().head_stereo:
        build("as2_piper_expansion_head", lambda robot: expansion(robot, True))
    else:
        build("as2_piper_expansion", expansion)
