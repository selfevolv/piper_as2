"""AS2 / D2 photo estimate, mm. See hardware/README.md before use."""

import cadquery as cq
import trimesh
from trimesh.viewer.notebook import scene_to_html

from assembly import BUILD

# Origin at the rail pattern centre. +X points towards the D2 base in the image.
RAIL_HOLES = [(x, y) for x in (-60, 0, 60) for y in (-76, 76)]
PLATE_T = 5
FLANGE_X, PITCH = 42, 90
FLANGE_HOLES = [(FLANGE_X + x, y) for x in (-PITCH / 2, PITCH / 2)
                for y in (-PITCH / 2, PITCH / 2)]


def plate(holes=FLANGE_HOLES):
    # Mirror the visible edge and windows. Leave the occluded centre solid.
    edge = [(-38, 0), (-89, 85), (68, 85), (96, 48)]
    outline = edge + [(x, -y) for x, y in reversed(edge[1:])]
    part = (cq.Workplane().polyline(outline).close().extrude(PLATE_T)
            .edges("|Z").fillet(5))
    windows = [
        [(-73, 64), (-36, 6), (-14, 41)],
        [(-51, 71), (-10, 48), (-5, 71)],
        [(4, 73), (1, 53), (51, 53)],
        [(23, 71), (69, 54), (53, 71)],
    ]
    for window in windows:
        tool = (cq.Workplane().polyline(window).close().extrude(PLATE_T)
                .edges("|Z").fillet(2.5))
        part = part.cut(tool).cut(tool.mirror("XZ"))
    return (part.faces(">Z").workplane().pushPoints(RAIL_HOLES)
            .cboreHole(5, 10, 1.2).faces(">Z").workplane()
            .pushPoints(holes).hole(5))


def flange():
    # Separate visual reference only. The joint and spacer details are hidden.
    return (cq.Workplane(origin=(FLANGE_X, 0, PLATE_T)).rect(106, 106)
            .extrude(10).edges("|Z").fillet(8).edges(">Z").chamfer(0.8)
            .faces(">Z").workplane().rect(PITCH, PITCH, forConstruction=True)
            .vertices().cboreHole(5, 10, 3))


def main():
    BUILD.mkdir(exist_ok=True)
    stem = BUILD / "as2_d2_estimate"
    base = plate()
    model = cq.Assembly(name="photo_estimate")
    scene = trimesh.Scene()
    for name, part, rgb in [("adapter_estimate", base, (0.76, 0.8, 0.86)),
                            ("flange_reference", flange(), (0.33, 0.46, 0.61))]:
        if part.solids().size() != 1 or not part.val().isValid():
            raise ValueError(name)
        model.add(part, name=name, color=cq.Color(*rgb))
        vertices, faces = part.val().tessellate(0.03)
        mesh = trimesh.Trimesh([(v.x, v.z, -v.y) for v in vertices], faces)
        mesh.apply_scale(0.001)
        mesh.unmerge_vertices()
        mesh.visual.face_colors = [round(c * 255) for c in rgb] + [255]
        scene.add_geometry(mesh, node_name=name, geom_name=name)
    base.val().exportStep(str(BUILD / "as2_d2_plate_estimate.step"))
    model.export(str(stem.with_suffix(".step")))
    scene.set_camera(angles=(-0.88, 0.74, 0), distance=0.32, center=scene.centroid)
    scene.export(stem.with_suffix(".glb"))
    stem.with_suffix(".html").write_text(scene_to_html(scene), encoding="utf-8")


if __name__ == "__main__":
    main()
