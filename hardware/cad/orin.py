"""Rail-free AS2 compute dock, exterior study in mm. +X faces the plugs."""

import math

import cadquery as cq
import trimesh
from trimesh.viewer.notebook import scene_to_html
from trimesh.visual import TextureVisuals
from trimesh.visual.material import PBRMaterial

from assembly import BUILD

# Estimates from product images, not manufacturing or connector specifications.
LENGTH, WIDTH, HEIGHT = 184, 110, 20
RECESS, MOUTH = 14, 70
FRONT = LENGTH / 2
PANEL = FRONT - RECESS
LAN_Y = -19
PANEL_Z = (HEIGHT + 3.15) / 2
ALLOY = (0.67, 0.72, 0.76)
BASE = (0.39, 0.44, 0.49)
METAL = (0.78, 0.81, 0.83)
DARK = (0.10, 0.13, 0.16)
BLACK = (0.035, 0.045, 0.055)
GOLD = (0.95, 0.65, 0.20)


def slot(x, y, z, width, height, depth, radius):
    return (cq.Workplane("YZ", origin=(x, y, z)).rect(width, height)
            .extrude(depth).edges("|X").fillet(radius))


def round_port(x, y, z, radius, depth):
    return cq.Workplane("YZ", origin=(x, y, z)).circle(radius).extrude(depth)


def dock():
    def layer(z, height, inset=0):
        body = (cq.Workplane("XY", origin=(0, 0, z))
                .rect(LENGTH - 2 * inset, WIDTH - 2 * inset)
                .extrude(height).edges("|Z").fillet(8 - inset))
        notch = (cq.Workplane("XY", origin=(FRONT - RECESS + 15 - inset, 0, -1))
                 .rect(30, MOUTH + 2 * inset).extrude(HEIGHT + 2)
                 .edges("|Z").fillet(3))
        return body.cut(notch)

    yield "base", layer(0, 2.6).edges("<Z").fillet(1), BASE
    yield "seam", layer(2.6, 0.55, 0.5), DARK
    shell = layer(3.15, HEIGHT - 3.15)
    # Only the long sides roll over into the lid. The front fascia stays flat.
    shell = shell.edges("|X and >Z").filter(lambda e: e.Length() > LENGTH / 2).fillet(5)
    mid = PANEL_Z
    lan, power, aux = LAN_Y, 1, 21
    recesses = [
        slot(PANEL - 8, lan, mid, 16.6, 13.6, 9, 1),
        slot(PANEL - 8, power, mid, 13, 12.6, 9, 1.4),
        round_port(PANEL - 8, aux, mid, 6.1, 9),
    ]
    wing = (WIDTH + MOUTH) / 4
    for y, radius in ((-wing, 1.9), (wing, 0.6)):
        recesses.append(slot(FRONT - 6, y, 7, 10, 4.4, 7, radius))
    for tool in recesses:
        shell = shell.cut(tool)
    yield "housing", shell, ALLOY

    jack = slot(PANEL - 8, lan, mid, 16.6, 13.6, 8, 1)
    opening = slot(PANEL - 7, lan, mid + 0.7, 13, 8.6, 8, 0.4)
    key = slot(PANEL - 7, lan, mid - 4, 6, 3, 8, 0.3)
    yield "network", jack.cut(opening).cut(key), DARK
    pins = [cq.Workplane().box(4.5, 0.43, 0.48)
            .translate((PANEL - 4.7, lan + i - 3.5, mid + 4.76)).val()
            for i in range(8)]
    yield "contacts", cq.Workplane(obj=cq.Compound.makeCompound(pins)), GOLD
    power_body = slot(PANEL - 8, power, mid, 13, 12.6, 7.7, 1.4)
    for y in (power - 3, power + 3):
        power_body = power_body.cut(round_port(PANEL - 6, y, mid, 2.3, 7))
    yield "power", power_body, (1.0, 0.61, 0.06)
    yield "socket_ring", round_port(PANEL - 8, aux, mid, 6.1, 8).cut(
        round_port(PANEL - 7, aux, mid, 5.1, 8)), METAL
    insert = round_port(PANEL - 7, aux, mid, 5.1, 6.6)
    for y, z in ((-2, 0), (2, 0), (0, 2), (0, -2)):
        insert = insert.cut(round_port(PANEL - 4, aux + y, mid + z, 0.72, 4))
    yield "round_insert", insert, DARK
    for side, y, radius in (("a", -wing, 1.9), ("b", wing, 0.6)):
        bezel = slot(FRONT - 6, y, 7, 10, 4.4, 6, radius)
        yield f"side_{side}", bezel.cut(slot(FRONT - 5, y, 7, 9, 3.4, 6, radius - 0.45)), METAL
        yield f"tongue_{side}", slot(FRONT - 5, y, 7, 7, 0.85, 4.5, 0.3), BLACK


def main():
    BUILD.mkdir(exist_ok=True)
    step = cq.Assembly(name="Orin_dock")
    scene = trimesh.Scene()
    for name, part, rgb in dock():
        shape = part.val()
        if not shape.isValid():
            raise ValueError(name)
        step.add(part, name=name, color=cq.Color(*rgb))
        verts, faces = shape.tessellate(0.05)
        mesh = trimesh.Trimesh([(v.x / 1000, v.z / 1000, -v.y / 1000) for v in verts], faces)
        mesh.unmerge_vertices()
        mesh.visual = TextureVisuals(material=PBRMaterial(
            baseColorFactor=[*rgb, 1.0], metallicFactor=0.42, roughnessFactor=0.6))
        scene.add_geometry(mesh, node_name=name, geom_name=name)
    step.export(str(BUILD / "orin.step"))
    scene.set_camera(angles=(-0.40, math.radians(56), 0), center=scene.centroid, distance=0.29)
    scene.export(BUILD / "orin.glb")
    (BUILD / "orin.html").write_text(scene_to_html(scene), encoding="utf-8")


if __name__ == "__main__":
    main()
