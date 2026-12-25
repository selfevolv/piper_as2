"""Build the local Three.js asset from Unitree's pinned AS2 URDF and binary STLs."""

import gzip
import json
from pathlib import Path
from urllib.request import urlopen
import xml.etree.ElementTree as ET

import numpy as np

REV = "42af0795621533717003885bdcbe1c88266a1ce4"
REPO = f"https://raw.githubusercontent.com/unitreerobotics/unitree_ros/{REV}/"
ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / ".cache/sensors/as2_model"
OUT = ROOT / "workstation/assets/as2"
STL = np.dtype([("normal", "<f4", 3), ("vertices", "<f4", (3, 3)), ("attr", "<u2")])


def source(name):
    file = SRC / Path(name).name
    if not file.exists():
        path = name if name == "LICENSE" else "robots/as2_description/" + name
        with urlopen(REPO + path, timeout=60) as response:
            file.write_bytes(response.read())
    return file


def vector(element, field):
    return list(map(float, element.attrib[field].split()))


def build():
    SRC.mkdir(exist_ok=True, parents=True)
    OUT.mkdir(exist_ok=True, parents=True)
    urdf = ET.parse(source("urdf/as2.urdf"))
    mjcf = ET.parse(source("as2.xml"))
    order = [el.attrib["joint"] for el in mjcf.findall("sensor/jointpos")]
    assert len(set(order)) == len(order) == 12
    assert order == [el.attrib["joint"] for el in mjcf.find("actuator")]
    links = {}
    binary = bytearray()
    for link in urdf.findall("link"):
        vis = link.find("visual")
        if vis is None:
            continue
        name = link.attrib["name"]
        assert vector(vis.find("origin"), "rpy") == vector(vis.find("origin"), "xyz") == [0, 0, 0]
        mesh = vis.find("geometry/mesh")
        assert "scale" not in mesh.attrib
        file = source("meshes/" + Path(mesh.attrib["filename"]).name)
        count = int.from_bytes(file.read_bytes()[80:84], "little")
        assert file.stat().st_size == 84 + count * STL.itemsize
        triangles = np.fromfile(file, dtype=STL, offset=84)["vertices"]
        vertices, indices = np.unique(triangles.reshape(-1, 3), axis=0, return_inverse=True)
        assert np.isfinite(vertices).all()
        links[name] = dict(offset=len(binary), vertices=len(vertices), indices=indices.size)
        binary.extend(vertices.astype("<f4").tobytes())
        binary.extend(indices.astype("<u4").tobytes())
    for joint in urdf.findall("joint"):
        if joint.get("type") == "floating":
            continue
        info = links[joint.find("child").attrib["link"]]
        origin = joint.find("origin")
        assert vector(origin, "rpy") == [0, 0, 0]
        info.update(parent=joint.find("parent").get("link"), xyz=vector(origin, "xyz"))
        if joint.get("type") != "fixed":
            assert joint.get("type") == "revolute"
            info.update(motor=order.index(joint.attrib["name"]), axis=vector(joint.find("axis"), "xyz"))
    assert len(links) == 17
    packed = gzip.compress(binary, compresslevel=6, mtime=0)
    (OUT / "model.bin.gz").write_bytes(packed)
    (OUT / "rig.json").write_text(json.dumps(dict(revision=REV, links=links), indent=2) + "\n")
    (OUT / "LICENSE").write_bytes(source("LICENSE").read_bytes())
    print(f"AS2: {len(links)} meshes, {len(order)} joints, {len(packed):,} bytes")


if __name__ == "__main__":
    build()
