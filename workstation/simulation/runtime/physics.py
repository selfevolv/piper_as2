"""Unactuated drop experiment in a Z-up plane, independent of the hardware SDK."""
import json
import xml.etree.ElementTree as ET
from time import perf_counter

import mujoco as mj
import numpy as np

from perception.state.robot_state import JOINTS
from simulation.scenes.assets import CACHE, MANIFEST, ROOT, REV, verify


def load_model(folder=CACHE, *, ground=None, stones=(), transform=None):
    verify(folder)
    root = ET.parse(folder / "as2.xml").getroot()
    root.find("compiler").set("meshdir", ".")
    if ground is None:
        ET.SubElement(root.find("worldbody"), "geom", type="plane", name="floor", size="0 0 0.05")
    else:
        heights, spacing = ground
        if not np.isfinite(heights).all() or spacing <= 0:
            raise ValueError("起点缺少连续地面")
        h,w = heights.shape
        bottom = float(heights.min())
        span = max(.01,float(heights.max())-bottom)
        ET.SubElement(root.find("asset"),"hfield",name="surface",nrow=str(h),ncol=str(w),
                      size=f"{(w-1)*spacing/2} {(h-1)*spacing/2} {span} 0.1")
        ET.SubElement(root.find("worldbody"),"geom",type="hfield",name="floor",hfield="surface",
                      pos=f"0 0 {bottom}")
    for index, (x, y, angle) in enumerate(stones):
        body = ET.SubElement(root.find("worldbody"), "body", name=f"stone{index}",
                             pos=f"{x} {y} .014", quat=f"{np.cos(angle/2)} 0 0 {np.sin(angle/2)}")
        ET.SubElement(body, "freejoint")
        ET.SubElement(body, "geom", type="box", size=".021 .015 .012", density="2600")
    if transform:
        # VFS resolves basenames first. Both vendors ship base_link.STL.
        assets = {}
        for mesh in root.findall("asset/mesh"):
            mesh.set("file", (folder / mesh.get("file")).resolve().as_posix())
    else:
        assets = {n: (folder / n).read_bytes() for n in MANIFEST["sha256"] if n.endswith(".STL")}
    xml = ET.tostring(root, encoding="unicode")
    model = mj.MjModel.from_xml_string(transform(xml) if transform else xml, assets=assets)
    if ground is not None:
        model.hfield_data[:] = ((heights-bottom)/span).ravel()
    rig = json.loads((ROOT / "workstation/assets/as2/rig.json").read_text())
    expected = (12, 19+7*len(stones), 18+6*len(stones))
    if rig["revision"] != REV or (transform is None and (model.nu, model.nq, model.nv) != expected):
        raise ValueError("模型版本、自由度或电机数量不符")
    for i, name in enumerate(JOINTS):
        joint = model.joint(name)
        link = rig["links"][name.removesuffix("_joint")]
        if (model.actuator_trnid[i, 0] != joint.id or link["motor"] != i
                or not np.allclose(joint.axis, link["axis"])):
            raise ValueError(f"模型关节映射或轴方向不符：{name}")
    return model


class Drop:
    def __init__(self):
        self.model = load_model()
        self.data = mj.MjData(self.model)
        self.indices = [int(self.model.joint(name).qposadr[0]) for name in JOINTS]
        self.dt = float(self.model.opt.timestep)
        self.reset()

    def reset(self):
        mj.mj_resetData(self.model, self.data)
        # The XML defaults for the calves are outside their physical joint limits.
        self.data.qpos[self.indices] = [0, .75, -1.5] * 4
        self.data.qpos[2] = .65
        mj.mj_forward(self.model, self.data)
        self.frame = 0

    def step(self, count=1):
        if count <= 0:
            raise ValueError("step count must be positive")
        mj.mj_step(self.model, self.data, nstep=count)
        if np.any(self.data.warning.number) or not np.isfinite(self.data.qpos).all():
            raise RuntimeError("物理解算异常，已停止")
        self.frame += count

    def observe(self):
        q = self.data.qpos
        return dict(frame=self.frame, time=round(float(self.data.time), 9), step=self.dt,
                    source="mujoco", experiment="passive_drop", valid=True,
                    position_m=q[:3].tolist(), quaternion_wxyz=q[3:7].tolist(),
                    contacts=self.data.ncon,
                    joints_rad=dict(zip(JOINTS, q[self.indices].tolist())))


def check():
    sim = Drop()
    start = perf_counter()
    sim.step(5000)
    wall = perf_counter() - start
    return dict(revision=REV, engine=mj.__version__, elapsed=wall,
                rtf=sim.data.time / wall, state=sim.observe())
