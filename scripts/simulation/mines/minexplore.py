"""Read the pinned MineXplore MJCF with MuJoCo's native coordinate transforms."""

import hashlib
import io
import json
from pathlib import Path
import subprocess
import zipfile

import mujoco as mj
import numpy as np
import trimesh
from PIL import Image

SCENES = {"minexplore": "MineXplore · 智利铜矿"}
REV = "5dd035ae8cdd240ba17b871168c9e74282b4cef8"
SOURCE = "https://github.com/Buildmachineslab/MineXplore"
URL = f"https://codeload.github.com/Buildmachineslab/MineXplore/zip/{REV}"
DIGEST = "d5fa3d3de03d35c63d233f8b9a43fdd472ca3784003dd10bee6858fd51585784"


def checked(path):
    return path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == DIGEST


def fetch(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    archive = root / "upstream.zip"
    if not checked(archive):
        tmp = archive.with_suffix(".part")
        subprocess.run(
            ["curl", "-fsSL", "--retry", "3", "--max-time", "300", URL, "-o", str(tmp)], check=True
        )
        if not checked(tmp):
            raise ValueError("MineXplore archive checksum mismatch")
        tmp.replace(archive)
    with zipfile.ZipFile(archive) as z:
        for name in ("LICENSE", "README.md"):
            (root / name).write_bytes(z.read(f"MineXplore-{REV}/{name}"))
    (root / "source.json").write_text(
        json.dumps(
            dict(
                source=SOURCE,
                revision=REV,
                url=URL,
                sha256=DIGEST,
                license="MIT",
                attribution="Seetharamu, Praharaj & M.R.V. (2026), derived from Leung et al. (2017)",
            ),
            indent=2,
        ),
        encoding="utf8",
    )


def geometry(root: Path, scene: str):
    archive = root / "upstream.zip"
    if not checked(archive) or scene not in SCENES:
        raise ValueError("Missing or invalid MineXplore source")
    prefix = f"MineXplore-{REV}/mining_env/mining_information_xml/"
    with zipfile.ZipFile(archive) as z:
        assets = {
            a[len(prefix) :]: z.read(a)
            for a in z.namelist()
            if a.startswith(prefix + "meshes/") and a.endswith((".png", ".obj"))
        }
        model = mj.MjModel.from_xml_string(
            z.read(prefix + "chilean_mine_geometry.xml").decode(), assets=assets
        )
    d = mj.MjData(model)
    mj.mj_forward(model, d)
    # Use the original 1186 convex rock pieces and three sloping floor sections.
    # The decorative octagonal inner shell would narrow the physical corridor.
    vertices, faces, solid, offset = [], [], [], 0
    for i in range(model.ngeom):
        if not model.geom_contype[i]:
            continue
        name = model.geom(i).name
        if model.geom_type[i] == mj.mjtGeom.mjGEOM_MESH:
            index = model.geom_dataid[i]
            v, f = model.mesh_vertadr[index], model.mesh_faceadr[index]
            points = model.mesh_vert[v : v + model.mesh_vertnum[index]]
            triangles = model.mesh_face[f : f + model.mesh_facenum[index]]
        else:
            box = trimesh.creation.box(extents=2 * model.geom_size[i])
            points, triangles = box.vertices, box.faces
        vertices.append(points @ d.geom_xmat[i].reshape(3, 3).T + d.geom_xpos[i])
        faces.append(triangles + offset)
        solid.extend([name.startswith("rock_")] * len(triangles))
        offset += len(points)
    mesh = trimesh.Trimesh(np.vstack(vertices), np.vstack(faces), process=False)
    body = model.body("mine_world").id
    rot = d.xmat[body].reshape(3, 3)
    # MJCF uses texuniform on meshes without UVs. Project per face in the
    # original mine frame so the baked texture also follows the inclined floor.
    axes = np.abs(mesh.face_normals @ rot).argmax(axis=1).repeat(3)
    mesh.unmerge_vertices()
    local = (mesh.vertices - d.xpos[body]) @ rot
    uv = (
        np.column_stack(
            (np.where(axes == 0, local[:, 1], local[:, 0]), np.where(axes == 2, local[:, 1], local[:, 2]))
        )
        / 3.5
    )
    texture = Image.open(io.BytesIO(assets["meshes/mine_texture_procedural_1024.png"]))
    mesh.visual = trimesh.visual.TextureVisuals(uv=uv, image=texture)
    mesh.face_attributes["solid"] = np.array(solid)
    # The default training anchor (82, 92) is in solid rock. The surveyed
    # tunnel_void cross section at x=82 is y=76.4..82.4 in mine-local metres.
    return mesh, rot @ [82.0, 79.4, 0.0] + d.xpos[body], rot[:2, 0]
