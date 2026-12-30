"""Build the 12 Ah AS2 inspection prototype directly from CAD and OEM meshes."""

from itertools import chain
from pathlib import Path

import cadquery as cq
import trimesh
from trimesh.viewer.notebook import scene_to_html

from assembly import BUILD, add_mesh, arm_plug, inspection_scene
from battery import CASE_X, pack
from geometry import INK, box
from inspection_shell import ICE, compact_parts

OUT = BUILD / "inspection_12ah"
PRINT = ("battery_tray", "battery_cap", "skin_rear_L", "skin_rear_R", "skin_nose", "skin_hatch")


def print_plate():
    """Geometry-only 3MF. Keep the two STL bodies separate on a 256 mm bed."""
    plate = trimesh.Scene()
    for name, x in [("battery_cap", 80), ("battery_tray", 176)]:
        mesh = trimesh.load_mesh(OUT / (name + ".stl"))
        mesh.apply_translation((x, 128, -mesh.bounds[0, 2]))
        plate.add_geometry(mesh, geom_name=name, node_name=name)
    plate.export(OUT / "battery_256.3mf")


def build():
    OUT.mkdir(parents=True, exist_ok=True)
    scene = inspection_scene()
    module = cq.Assembly(name="compact_power")
    for name, part, color in chain(pack(), arm_plug(), compact_parts()):
        obj = part.val()
        if not obj.isValid() or len(obj.Solids()) != 1:
            raise ValueError(name)
        if not name.startswith("gauge_"):
            module.add(part, name=name, color=cq.Color(*color))
        if name in PRINT:
            obj.exportStep(str(OUT / (name + ".step")))
            path = OUT / (name + ".stl")
            printable = obj
            if name.startswith("battery_"):
                printable = obj.rotate((0, 0, 0), (1, 0, 0), 180).translate((-CASE_X, 0, obj.BoundingBox().zmax))
            printable.exportStl(str(path), tolerance=0.04, angularTolerance=0.12, relative=False)
            mesh = trimesh.load_mesh(path)
            if not mesh.is_volume:
                raise ValueError(f"Open STL for {name}")
            print(name, mesh.extents.round(2))
        if name in ("skin_nose", "skin_rear_L", "skin_rear_R"):
            for suffix, z, rgb in (("", 134, ICE), ("_skirt", -66, INK)):
                piece = part.intersect(box((660, 300, 200), (-60, 0, z)))
                add_mesh(scene, name + suffix, piece.val(), rgb)
        else:
            add_mesh(scene, name, obj, color)
    scene.export(OUT / "assembly.glb")
    module.export(str(OUT / "compact_power.step"))
    print_plate()
    return scene


def viewer(scene):
    hook = "centerControls(scene,camera,controls);"
    template = scene_to_html(scene)
    if hook not in template:
        raise ValueError("Unknown viewer template")
    js = Path(__file__).with_suffix(".js").read_text(encoding="utf8")
    (OUT / "assembly.html").write_text(template.replace(hook, hook + js), encoding="utf8")


if __name__ == "__main__":
    viewer(build())
