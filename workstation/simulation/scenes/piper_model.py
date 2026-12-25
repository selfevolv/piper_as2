"""Compose the pinned AgileX PiPER URDF with a Unitree AS2 MJCF (SI units).

Run python -m simulation.scenes.piper_model with PYTHONPATH=workstation to populate the
verified asset cache. Mount, sensor proxies, TCP, pad friction, gravity
compensation and position servo parameters are simulation choices only.
"""
import json
from pathlib import Path
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np

from simulation.scenes.assets import ROOT, verified

CACHE = ROOT / ".cache/piper_model"
MANIFEST = json.loads(Path(__file__).with_name("piper-model.json").read_text())
REV = MANIFEST["revision"]
HOME = (0., 2., -1.4, 0., 1.058, 0.)
MOUNT = ".105 0 .115"
TCP = "0 0 .1258"


def verify(*, fetch=False):
    from tempfile import TemporaryDirectory
    from urllib.request import urlopen

    base = f"https://raw.githubusercontent.com/agilexrobotics/piper_ros/{REV}/"
    for name, digest in MANIFEST["sha256"].items():
        path = CACHE / name
        if not path.is_file() and fetch:
            prefix = "" if name == "LICENSE" else "src/piper_description/" + (
                "meshes/" if name.endswith(".STL") else "urdf/")
            CACHE.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=CACHE) as tmp:
                stage = Path(tmp) / name
                with urlopen(base + prefix + name, timeout=60) as response:
                    stage.write_bytes(response.read())
                if not verified(stage, digest):
                    raise ValueError(f"PiPER SHA-256 mismatch: {name}")
                stage.rename(path)
        if not path.is_file() or not verified(path, digest):
            raise ValueError(f"Check {path} and run python -m simulation.piper_model")


def _quat(rpy):
    quat = np.empty(4)
    mj.mju_euler2Quat(quat, np.fromstring(rpy, sep=" "), "XYZ")
    return " ".join(map(str, quat))


def _drive(body, actuator, joint):
    name = joint.get("name")
    limit = joint.find("limit")
    finger = joint.get("type") == "prismatic"
    # Use positive half-opening on both drives. URDF joint8 = -MJCF joint8.
    axis = "0 0 1" if name == "joint8" else joint.find("axis").get("xyz")
    bounds = "0 0.035" if name == "joint8" else f"{limit.get('lower')} {limit.get('upper')}"
    ET.SubElement(body, "joint", name=name, type="slide" if finger else "hinge",
                  axis=axis, range=bounds, armature=".015" if finger else ".04")
    effort = limit.get("effort")
    ET.SubElement(actuator, "position", name=name, joint=name, ctrlrange=bounds,
                  forcerange=f"-{effort} {effort}", kp="3500" if finger else "500",
                  dampratio="1")


def _geometry(body, asset, link):
    name = link.get("name")
    mesh = "piper_" + name
    ET.SubElement(asset, "mesh", name=mesh, file=(CACHE / (name + ".STL")).as_posix())
    if name not in ("link7", "link8"):
        ET.SubElement(body, "geom", type="mesh", mesh=mesh, name=mesh,
                      rgba=".33 .4 .47 1" if name in ("link2","link3","link5") else ".7 .73 .78 1")
        return
    # Convexifying the entire tapered finger would bridge the contact patch.
    # Approximate the STL section by two boxes and a flat compliant tip.
    side = "left" if name == "link7" else "right"
    ET.SubElement(body, "geom", type="mesh", mesh=mesh, contype="0", conaffinity="0",
                  group="1", rgba=".21 .23 .26 1")
    for label, pos, size in (
        ("pad", "0 -.010 .0045", ".013 .010 .0045"),
        ("shaft", "0 -.032 .009", ".018 .012 .008"),
        ("root", "0 -.060 .014", ".028 .016 .012"),
    ):
        ET.SubElement(body, "geom", name=f"{side}_{label}", type="box", pos=pos,
                      size=size, group="3", condim="4", friction="1.3 .004 .0001",
                      solref=".006 1", rgba=".24 .27 .29 1")


def attach(xml: str) -> str:
    verify()
    root = ET.fromstring(xml)
    base = root.find(".//body[@name='base_link']")
    if base is None:
        raise ValueError("Missing AS2 base_link")
    for name, pos, kind, size in (
        ("lidar_link", "-.17 0 .14", "cylinder", ".04 .035"),
        ("camera_link", ".295 0 .02", "box", ".018 .045 .014"),
    ):
        sensor = ET.SubElement(base, "body", name=name, pos=pos)
        ET.SubElement(sensor, "geom", name=name, type=kind, size=size,
                      mass="0", rgba=".2 .24 .27 1")
    urdf = ET.parse(CACHE / "piper_description.urdf")
    bodies = {"dummy_link": base}
    aliases = {"base_link": "piper_base_link", "link7": "left_finger", "link8": "right_finger"}
    for joint in urdf.findall("joint"):
        name = joint.find("child").get("link")
        origin = joint.find("origin")
        parent = bodies[joint.find("parent").get("link")]
        body = ET.SubElement(parent, "body", name=aliases.get(name, name),
                             pos=MOUNT if name == "base_link" else origin.get("xyz"),
                             quat=_quat(origin.get("rpy")), gravcomp="1")
        bodies[name] = body
        link = urdf.find(f"link[@name='{name}']")
        inertial = link.find("inertial")
        inertia = inertial.find("inertia")
        ET.SubElement(body, "inertial", pos=inertial.find("origin").get("xyz"),
                      mass=inertial.find("mass").get("value"),
                      fullinertia=" ".join(inertia.get(k) for k in "ixx iyy izz ixy ixz iyz".split()))
        if joint.get("type") != "fixed":
            _drive(body, root.find("actuator"), joint)
        _geometry(body, root.find("asset"), link)
    ET.SubElement(bodies["gripper_base"], "site", name="end_effector", pos=TCP, size=".003")
    # Both slides use positive half-opening. Couple fingers, never the payload.
    eq = ET.SubElement(root, "equality")
    ET.SubElement(eq, "joint", joint1="joint7", joint2="joint8",
                  polycoef="0 1 0 0 0", solref=".005 1")
    return ET.tostring(root, encoding="unicode")


if __name__ == "__main__":
    verify(fetch=True)
