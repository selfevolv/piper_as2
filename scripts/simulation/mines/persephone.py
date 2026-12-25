"""PERSEPHONE Koutzi mine. Read the upstream SDF/OBJ without loading Gazebo plugins."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET

REPO = "LTU-RAI/PERSEPHONE-WORLDS"
REV = "e19f36f687ea1561bbb274582c43b4ed00ca495c"
SOURCE = "https://github.com/" + REPO
URL = f"https://raw.githubusercontent.com/{REPO}/{REV}/"
INDEX = f"https://api.github.com/repos/{REPO}/git/trees/{REV}?recursive=1"
LICENSE = "https://creativecommons.org/licenses/by/4.0/legalcode.txt"
LICENSE_HASH = "9ba9550ad48438d0836ddab3da480b3b69ffa0aac7b7878b5a0039e7ab429411"
# Pin the 39 required paths and their upstream Git blob IDs, independent
# of GitHub API formatting. Exclude obsolete OBJs not used by any world.
DIGEST = "98225dc59ec316ceda727b5b2fd2311642dc1080bd5c118faa293fec6b6cb044"

# Surveyed floor points, in each SDF world frame. The narrow OBJ already has
# the authors' reduced cross section. The four rock objects begin at x=31.90
# or x=27.72 in the combined scene, so both approaches have >10 m of free path.
_VARIANTS = {
    "persephone": ("标准", "", (20, 0, -0.126567)),
    "persephone-narrow": ("狭窄", "-small", (20, 3, 0.797439)),
    "persephone-rockfall": ("落石", "-rockfall", (21, 0, -0.132162)),
    "persephone-deformed": ("变形", "-deformed", (24, 0, -0.146240)),
    "persephone-combined": ("变形与落石", "-deformed-and-rockfall", (17, 0, -0.138982)),
}
SCENES = {key: f"PERSEPHONE · {v[0]}" for key, v in _VARIANTS.items()}


def _manifest(path: Path) -> dict[str, str]:
    try:
        tree = json.loads(path.read_bytes())
        entries = {
            item["path"]: item["sha"]
            for item in tree["tree"]
            if item["type"] == "blob"
            and "/Koutzi-UG-Mine_" not in item["path"]
            and item["path"].startswith(("README.md", "worlds/Koutzi-UG-Mine", "meshes/Koutzi-UG-Mine"))
        }
    except (AttributeError, FileNotFoundError, KeyError, TypeError, ValueError):
        return {}
    digest = hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()
    return entries if tree.get("sha") == REV and digest == DIGEST else {}


def _blob(path: Path) -> str:
    digest = hashlib.sha1(f"blob {path.stat().st_size}\0".encode())
    with path.open("rb") as f:
        return hashlib.file_digest(f, lambda: digest).hexdigest()


def _get(path: Path, url: str, check):
    if path.is_file() and check(path):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(path.suffix + ".part")
    subprocess.run(["curl", "-fsSL", "--retry", "3", "--max-time", "360", url, "-o", str(part)], check=True)
    if not check(part):
        raise ValueError(f"PERSEPHONE checksum mismatch: {url}")
    part.replace(path)


def fetch(root: Path):
    """Verify locally first. Re-download only missing or damaged originals."""
    index = root / "tree.json"
    _get(index, INDEX, _manifest)
    files = _manifest(index)
    _get(
        root / "CC-BY-4.0.txt", LICENSE, lambda p: hashlib.sha256(p.read_bytes()).hexdigest() == LICENSE_HASH
    )

    def download(name):
        _get(root / name, URL + name, lambda p: _blob(p) == files[name])

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(download, files))
    source = dict(
        source=SOURCE,
        revision=REV,
        url=URL,
        gitBlobs=files,
        license="CC BY 4.0",
        licenseUrl=LICENSE,
        licenseSha256=LICENSE_HASH,
        attribution="Theodoros Antonios Frantzis, Akash Patel, Vignesh Kottayam Viswanathan. "
        "PERSEPHONE, EU grant 101138451. Mine data courtesy of Grecian Magnesite.",
        changes="Derived geometry uses SDF poses and vertex colors sampled from the diffuse texture.",
    )
    (root / "source.json").write_text(json.dumps(source, indent=2), encoding="utf8")


def _model(root: Path, name: str):
    # This release has a malformed introductory XML comment in each .sdf.
    # Repair just the missing closing '-' in memory, preserving the original.
    text = (root / "worlds" / (name + ".sdf")).read_text(encoding="utf-8")
    world = ET.fromstring(text.replace("multiple robots->", "multiple robots-->"))
    if world.findtext("world/include/uri") != f"model://{name}":
        raise ValueError(f"Unexpected Koutzi model in {name}")
    model = ET.parse(root / "meshes" / name / "model.sdf").find("model")
    collision = model.findtext("link/collision/geometry/mesh/uri")
    visual = model.findtext("link/visual/geometry/mesh/uri")
    if not collision or visual != collision or not collision.startswith(f"model://{name}/meshes/"):
        raise ValueError(f"Visual and collision meshes must refer to the same {name} OBJ")
    obj = root / "meshes" / name / "meshes" / Path(collision).name
    x, y, z, roll, pitch, yaw = map(float, model.findtext("pose").split())
    if any((roll, pitch, yaw)) or model.find(".//scale") is not None:
        raise ValueError(f"Unsupported Koutzi transform in {name}")
    return obj, (x, y, z)


def geometry(root: Path, scene: str):
    """Assemble the complete metre-scale floor, walls, roof and debris in Z-up coordinates."""
    import trimesh

    _, suffix, start = _VARIANTS[scene]
    name = "Koutzi-UG-Mine" + suffix
    files = _manifest(root / "tree.json")
    if not files or any(
        _blob(root / path) != oid
        for path, oid in files.items()
        if path == f"worlds/{name}.sdf" or path.startswith(f"meshes/{name}/")
    ):
        raise ValueError(f"Unverified {name} assets, run fetch again")
    obj, translation = _model(root, name)
    mesh = trimesh.load_mesh(obj, process=False, maintain_order=True)
    # The simulator shares one topology for collision and rendering. Sample
    # the upstream diffuse texture once per vertex, retaining OBJ face indices.
    mesh.visual = mesh.visual.to_color()
    if "rockfall" in suffix:
        # Blender's four rock objects follow the mine shell in both pinned
        # OBJs. Mark their faces as solids so the floor tracer cannot climb
        # onto a boulder's bottom cap where it intersects the tunnel floor.
        data = obj.read_bytes()
        rock_start = data.count(b"\nv ", 0, data.index(b"\no rock1"))
        mesh.face_attributes["solid"] = mesh.faces.min(axis=1) >= rock_start
    return mesh.apply_translation(translation), start, (1, 0)
