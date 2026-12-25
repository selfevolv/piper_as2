"""DARPA SubT NIOSH. Read the original SDF and Fuel archives without running Gazebo."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
from urllib.parse import quote
import xml.etree.ElementTree as ET
from zipfile import ZipFile

SCENES = {"niosh-ex": "NIOSH · EX", "niosh-sr": "NIOSH · SR"}

# Centre of the entry gallery, sampled at the uppermost drivable surface.
# The coarse gap shell lies BELOW this floor, sometimes several metres away.
START = {"niosh-ex": (33.0, 0.0, 0.5087), "niosh-sr": (14.0, 0.0, 0.0316)}
SOURCE = "https://github.com/osrf/subt"
REV = "083c6a8acb0c25aa1a35e34517e628cd3b52ae77"
FUEL = "https://fuel.gazebosim.org/1.0/OpenRobotics/models/"
LICENSES = {
    "Apache-2.0": "074e6e32c86a4c0ef8b3ed25b721ca23aca83df277cd88106ef7177c354615ff",
    "CC-BY-4.0": "d557539df68e771cc1eedcc91d13f70fca930e508d11eedcafa4b15db49e3744",
    "CC0-1.0": "a2010f343487d3f7618affe54f789f5487602331c0a8d03f49e9a7c547cf0499",
}
FILES = {
    "LICENSE": "9591247ed645849fb550816c06e7d3fc036c0633b7c5c1347c1aa70a8ef67580",
    "README.md": "85e2aba05c751cd9f8c55cd9279e4465e331091ee0e7cb8cf422d797277e28dd",
    "niosh_ex_config_a.dat": "1dcfe75f6e22be470fffb7086faa7aa20e60930cbb3b080f0fe5c3ae5b9d9540",
    "niosh_ex_config_a.dot": "6eb2420bc0a092ce58c6a873b9a3cd1e30ceb136ed2264aef61f1a468d670169",
    "niosh_ex_config_a.sdf": "37b7bb3a322c49f6da07ef402454246285280e9667064c923b4f27ff581c3d2d",
    "niosh_ex_config_b.dat": "1dcfe75f6e22be470fffb7086faa7aa20e60930cbb3b080f0fe5c3ae5b9d9540",
    "niosh_ex_config_b.dot": "6eb2420bc0a092ce58c6a873b9a3cd1e30ceb136ed2264aef61f1a468d670169",
    "niosh_ex_config_b.sdf": "078c920843394699e5ed6a5db078822b9a881690250be7ed8f0d15da101ab5e1",
    "niosh_sr_config_a.dat": "86340607daba66b9b06918e74670aa86236a1874644bed3a22fa242892c630d9",
    "niosh_sr_config_a.dot": "b1aac1226508ea4c06434448a0ecfdbecf082586dc8f0b41083e06f8bd6465aa",
    "niosh_sr_config_a.sdf": "98e4f99ea26f2a30e8179483afc68d07e95378a59154579ba4590756a6d1d4e6",
    "niosh_sr_config_b.dat": "86340607daba66b9b06918e74670aa86236a1874644bed3a22fa242892c630d9",
    "niosh_sr_config_b.dot": "b1aac1226508ea4c06434448a0ecfdbecf082586dc8f0b41083e06f8bd6465aa",
    "niosh_sr_config_b.sdf": "1cbf4b8d4cafe257a605a9f55bee6a83e23ef1d3f28d19af19e0a919042fb584",
}
# Fuel version, license and raw ZIP digest, including texture and detector dependencies.
MODELS = {
    "Artifact Proximity Detector": (
        7,
        "CC-BY-4.0",
        "ec768800e37d89b83873a7f44c58a0de0694de9d69289172513ae3ac1fd377ea",
    ),
    "Base Station": (9, "CC0-1.0", "9fb980cf8ca26dae8c81f66ab4eae8fb2311e1004bd03144b116f5a0b77c773d"),
    "Black and Decker Cordless Drill": (
        6,
        "CC0-1.0",
        "6a19d656a05c4ad509c53eaefaaedb5603e590fdce301c8961d5bf146ba358d5",
    ),
    "Fiducial": (4, "CC0-1.0", "dcd536f3be33909b04adc447725d5bb1f2121ef4a280bbd714e76b9613e322da"),
    "Fire Extinguisher": (6, "CC0-1.0", "05e494d6982be1ba7dd14569e20ed4ec6c6b805b15e8b6217d6531ba13cbf9dd"),
    "JanSport Backpack Red": (
        6,
        "CC0-1.0",
        "5eccf9854e6e51babe11af20d462850cb1c3bc3d5248b398eb15ae947708e708",
    ),
    "Jersey Barrier": (6, "CC0-1.0", "8b813dbb19a9c5c24f426d03e389f83d9c37fa5eaf0380e3539929275b8fb0ea"),
    "NIOSH EX Course Section 01": (
        5,
        "CC-BY-4.0",
        "a46df358b8dbb29b45da59b06a1af198df9f8e20a9d04f2050eb76ac5b2a6747",
    ),
    "NIOSH EX Course Section 02": (
        7,
        "CC-BY-4.0",
        "b202e024602b1e4d7cc0fd2ae1fb7d42bdb6a7441f1b8bc59215c23f8bba2e3c",
    ),
    "NIOSH EX Course Section 03": (
        5,
        "CC-BY-4.0",
        "4707a39437ac71a834e34fa79946c442ed3a936f0fed105a3b177b3c27bde243",
    ),
    "NIOSH EX Course Section 04": (
        5,
        "CC-BY-4.0",
        "615c0591ef2d96f0a5b3c01202de27b3517c6468293e23d72cc258dbf4e8b010",
    ),
    "NIOSH EX Course Section 05": (
        4,
        "CC-BY-4.0",
        "fe4e9ef5af7207c9a74f3b7d6c910f9d26923d882dcbb4dac0fb169651309673",
    ),
    "NIOSH EX Course Section 06": (
        7,
        "CC-BY-4.0",
        "c5c53f64b49179970e1c709c0f2b47f000b200dc853fb0e734d84bf29b8283e2",
    ),
    "NIOSH EX Course Shell": (
        4,
        "CC-BY-4.0",
        "dfad261a8275ceed68d12fcfd525cade353810cb34e456a3a6becbd924873111",
    ),
    "NIOSH SR Course Section 01": (
        6,
        "CC-BY-4.0",
        "88b50799422d89da66b690da4caec3a032a46d7b22ba439ee089218fcf912187",
    ),
    "NIOSH SR Course Section 02": (
        5,
        "CC-BY-4.0",
        "9275ef2049aa83fae555ee41ef42b05a015622656f39bdf5ecfaec7c5cd477b8",
    ),
    "NIOSH SR Course Section 03": (
        6,
        "CC-BY-4.0",
        "6cb163be8bf6d30364116bcd049cb7bff5f20946e6d3ac8be2dc5dae46269716",
    ),
    "NIOSH SR Course Section 04": (
        6,
        "CC-BY-4.0",
        "867451c8ac5f2b527090feb64ac4ac1c813f311d6465f2d45a885dea982b9b45",
    ),
    "NIOSH SR Course Section 05": (
        6,
        "CC-BY-4.0",
        "2f85bcbbb5084d53c8d2a03b385940ef0d93328c1defa9e0fe038a56aa08fb67",
    ),
    "NIOSH SR Course Section 06": (
        4,
        "CC-BY-4.0",
        "c14727534dcc121ad2847f15c17f33f3b70a24db4a7c3548ade0fcc6c520ce6f",
    ),
    "NIOSH SR Course Section 07": (
        7,
        "CC-BY-4.0",
        "61e7714acde5f90e30017fa2b6c2db42b8d9c25b554ea3f3d6f831919c48441d",
    ),
    "NIOSH SR Course Section 08": (
        6,
        "CC-BY-4.0",
        "f4f5d72829301acef27ea656086e58782f813a79f2aad1fad6a51aab06295867",
    ),
    "NIOSH SR Course Section 09": (
        6,
        "CC-BY-4.0",
        "0e14c6c06a827947999be27025f44ff9bec2bfc8d830bfe8f8f9ddbf370ad9f0",
    ),
    "NIOSH SR Course Section 10": (
        6,
        "CC-BY-4.0",
        "8772e3830c05b9a471dc46a928005a6d97a50d8c66fa47d68c48106f1e2a94d9",
    ),
    "NIOSH SR Course Section 11": (
        7,
        "CC-BY-4.0",
        "f590c1bba8309556d311fe9ade155d34a3384e10118deb8dae0bc7589540af53",
    ),
    "NIOSH SR Course Shell": (
        4,
        "CC-BY-4.0",
        "bec56a161eea2e193742ed0f7a5dabb26819c3ee5092f2cbc5dc1dfa894fc30b",
    ),
    "NIOSH Staging Area": (
        11,
        "CC-BY-4.0",
        "d99e3e61d8b8df7194d7ec541e1db48f3248bd95666f4c1639d75f8551b0285f",
    ),
    "Rescue Randy Sitting": (
        8,
        "CC0-1.0",
        "611ef9ddadfba16be25963f2b79967fec6493c638ca77d0652f18fbbc5202fb3",
    ),
    "Samsung J8 Black": (10, "CC0-1.0", "6662559e5ce93f9786b2bf923788531ebe25b696316d2833954818d0d1bb9bfb"),
    "Tunnel Tile 1": (6, "CC-BY-4.0", "dff17a3e6e6f553544bc4ac7941f8b4458cfdf8d6f416f4226461f8556962c7e"),
    "Tunnel Tile Blocker": (
        13,
        "CC0-1.0",
        "4210b42b0d1b9c91deff17608a9e33ae5869dd9c8134d554d7597de7673323f5",
    ),
}


def _checked(path: Path, digest: str) -> bool:
    if not path.is_file():
        return False
    with path.open("rb") as raw:
        return hashlib.file_digest(raw, "sha256").hexdigest() == digest


def _download(path, url, digest):
    if not _checked(path, digest):
        with tempfile.TemporaryDirectory(dir=path.parent) as temp:
            partial = Path(temp) / "asset"
            subprocess.run(
                ["curl", "-fsSL", "--retry", "3", "--max-time", "300", url, "-o", str(partial)], check=True
            )
            if not _checked(partial, digest):
                raise ValueError(f"NIOSH checksum mismatch for {url}")
            partial.replace(path)


def fetch(root: Path):
    """Pin both configs, connectivity graphs and all direct and indirect Fuel models."""
    (root / "models").mkdir(parents=True, exist_ok=True)
    entries = {}
    for name, digest in FILES.items():
        path = f"subt_ign/worlds/{name}" if name.startswith("niosh_") else name
        entries[name] = dict(
            url=f"https://raw.githubusercontent.com/osrf/subt/{REV}/{path}",
            sha256=digest,
            license="Apache-2.0",
        )
    for name, digest in LICENSES.items():
        url = f"https://raw.githubusercontent.com/spdx/license-list-data/v3.26.0/text/{name}.txt"
        entries[f"{name}.txt"] = dict(url=url, sha256=digest)
    for name, (version, license_id, digest) in MODELS.items():
        slug = quote(name)
        entries[f"models/{name}.zip"] = dict(
            url=f"{FUEL}{slug}/{version}/{slug}.zip",
            version=version,
            sha256=digest,
            license=license_id,
            metadata=FUEL + slug,
            owner="OpenRobotics",
        )

    def ensure(name):
        entry = entries[name]
        _download(root / name, entry["url"], entry["sha256"])
        if name.endswith(".zip"):
            with ZipFile(root / name) as z:
                config = ET.fromstring(z.read("model.config").strip())
                entry["authors"] = [tag.text for tag in config.findall("author/name")]

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(ensure, entries))
    source = dict(
        source=SOURCE,
        revision=REV,
        license="Apache-2.0, CC-BY-4.0, CC0-1.0",
        attribution="Open Source Robotics Foundation, OpenRobotics and individual model authors",
        changes="Config A static collision meshes and boxes in metres with sampled vertex colors. "
        "No Gazebo plugins or lights. Original config A and B files retained.",
        files=entries,
    )
    (root / "source.json").write_text(json.dumps(source, indent=2, ensure_ascii=False), encoding="utf8")


def _pose(node):
    from trimesh.transformations import euler_matrix

    x, y, z, roll, pitch, yaw = map(float, node.findtext("pose", "0 0 0 0 0 0").split())
    mat = euler_matrix(roll, pitch, yaw)
    mat[:3, 3] = x, y, z
    return mat


def _vertex_colors(primitive, texture, archive, textures):
    """Sample the albedo once per corner, averaging UV seams at welded vertices."""
    import numpy as np
    from PIL import Image

    if not texture and primitive.material:
        diffuse = primitive.material.effect.diffuse
        if hasattr(diffuse, "sampler"):
            texture = diffuse.sampler.surface.image.path
    if not texture or not primitive.texcoordset:
        return None
    # Resolve shared Fuel texture URLs only against pinned local archives.
    source = Path(archive.filename)
    if "/models/" in texture:
        owner = texture.split("/models/")[1].split("/")[0].lower()
        source = source.with_name(next(m for m in MODELS if m.lower() == owner) + ".zip")
    asset = "materials/textures/" + texture.split("/")[-1]
    if (source, asset) not in textures:
        with ZipFile(source) as z, Image.open(io.BytesIO(z.read(asset))) as image:
            image.draft("RGB", (512, 512))
            textures[source, asset] = np.asarray(image.convert("RGB"))
    rgb = textures[source, asset]
    h, w = rgb.shape[:2]
    u, v = primitive.texcoordset[0].T
    samples = rgb[np.floor(-v * h).astype(int) % h, np.floor(u * w).astype(int) % w]
    corners = samples[primitive.texcoord_indexset[0].ravel()]
    vertices = primitive.vertex_index.ravel()
    count = np.bincount(vertices, minlength=len(primitive.vertex)).clip(min=1)
    return np.uint8(
        np.column_stack([np.bincount(vertices, c, minlength=len(count)) / count for c in corners.T])
    )


def _collada(archive, mesh, materials, textures):
    import collada
    import numpy as np
    import trimesh

    # Pycollada applies each node transform. Scale both vertex and translated
    # coordinates by the declared length unit (often centimetres).
    dae = archive.read(mesh.findtext("uri"))
    doc = collada.Collada(io.BytesIO(dae), aux_file_loader=lambda _: None)
    if doc.assetInfo.upaxis != "Z_UP":
        raise ValueError(f"unexpected COLLADA up axis in {archive.filename}")
    scale = np.fromstring(mesh.findtext("scale", "1 1 1"), sep=" ") * doc.assetInfo.unitmeter
    parts = []
    for geom in doc.scene.objects("geometry"):
        name = geom.original.name.removesuffix("Mesh")
        texture = materials.get(name, materials.get(None))
        for p in geom.primitives():
            if hasattr(p, "triangleset"):
                p = p.triangleset()
            colors = _vertex_colors(p, texture, archive, textures)
            parts.append(
                trimesh.Trimesh(p.vertex * scale, p.vertex_index, vertex_colors=colors, process=False)
            )
    if not parts:
        raise ValueError(f"empty COLLADA in {archive.filename}")
    return trimesh.util.concatenate(parts)


def _model(file, textures):
    import trimesh

    parts = []
    with ZipFile(file) as archive:
        model = ET.fromstring(archive.read("model.sdf")).find("model")
        materials = {
            v.findtext("geometry/mesh/submesh/name"): v.findtext("material/pbr/metal/albedo_map")
            for v in model.findall("link/visual")
        }
        for link in model.findall("link"):
            for collision in link.findall("collision"):
                box = collision.findtext("geometry/box/size")
                if box:
                    part = trimesh.creation.box([float(x) for x in box.split()])
                else:
                    part = _collada(archive, collision.find("geometry/mesh"), materials, textures)
                parts.append(part.apply_transform(_pose(link) @ _pose(collision)))
    # The fiducial contains no collisions. Plugin XML is never executed.
    return trimesh.util.concatenate(parts) if parts else None


def _includes(root, scene):
    if scene not in SCENES:
        raise ValueError(f"unknown NIOSH scene {scene}")
    world_path = root / (scene.replace("-", "_") + "_config_a.sdf")
    if not _checked(world_path, FILES[world_path.name]):
        raise ValueError(f"missing or invalid NIOSH world: {world_path.name}")
    world = ET.parse(world_path)
    refs = [(node.findtext("uri").strip().split("/")[-1], node) for node in world.findall("world/include")]
    # Tunnel Tile Blocker references textures in another Fuel model.
    for name in {name for name, _ in refs} | {"Tunnel Tile 1"}:
        if not _checked(root / "models" / (name + ".zip"), MODELS[name][2]):
            raise ValueError(f"missing or invalid NIOSH model: {name}")
    return refs


def geometry(root: Path, scene: str):
    """Assemble all SDF collision instances in metres, in SubT world coordinates."""
    import trimesh

    instances, models, textures = [], {}, {}
    for name, include in _includes(root, scene):
        if name not in models:
            models[name] = _model(root / "models" / (name + ".zip"), textures)
        model = models[name]
        if model is not None:
            instances.append(model.copy().apply_transform(_pose(include)))
    return trimesh.util.concatenate(instances), START[scene], (1.0, 0.0)
