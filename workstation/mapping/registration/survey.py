"""Build an unpublished revision from a read-only copy of the parent geometry."""
import hashlib
import json
import math
import struct
import subprocess
import tempfile
from zipfile import ZipFile

import numpy as np

from mapping.grid.grid_io import read_map
from mapping.registration.local_map import read_reference_map, cloud_file
from mapping.registration.survey_merge import merge_survey


def available(folder, info, grid, cloud):
    if not (info.get("origin") == "real" and cloud and cloud.suffix.lower() == ".pcd"
            and grid.get("version") and grid.get("mode") == "trinary" and not grid.get("yaw")):
        return False
    try:
        if (folder/"registration.json").is_symlink():
            return False
        registration = json.loads((folder/"registration.json").read_bytes())
        return (registration.get("heightFrame") == "ground" and math.isfinite(registration["lidarHeight"])
                and (info.get("mode") != "survey" or (folder/"memory.db").is_file()))
    except (AttributeError, OSError, TypeError, ValueError, KeyError):
        return False


def fingerprint(folder):
    digest = hashlib.sha256()
    for path in (cloud_file(folder), folder/"registration.json", folder/"poses.json", folder/"memory.db"):
        if path is None:
            raise ValueError("原图点云已移除")
        if path.is_file():
            if path.is_symlink():
                raise ValueError("地图文件不能是链接")
            with path.open("rb") as src:
                while block := src.read(1024**2):
                    digest.update(block)
    digest.update(read_map(folder, include_pixels=False)["version"].encode())
    return digest.hexdigest()


class SurveyBuilder:

    def __init__(self, folder, parent, data):
        kind, seconds = data.get("kind"), data.get("seconds")
        radius = data.get("radius") if kind == "patch" else None
        if kind not in ("extend", "patch") or type(seconds) is not int or not 5 <= seconds <= 120:
            raise ValueError("请选择续建或补扫，采集 5 至 120 秒")
        if kind == "patch" and (type(radius) not in (int, float) or not math.isfinite(radius) or radius <= 0):
            raise ValueError("请输入有效补扫半径")
        self.folder = folder
        self.resolution = read_map(folder, include_pixels=False)["resolution"]
        self.options = dict(kind=kind, seconds=seconds, radius=radius, parent=parent["id"], origin="real")
        self.poses = []
        self.prior = parent.get("mode") == "survey"
        initial = data.get("initialPose")
        if initial is not None:
            if (data.get("samePose") or not isinstance(initial, list) or len(initial) != 3
                    or not all(type(v) in (int, float) and math.isfinite(v) for v in initial)):
                raise ValueError("请提供雷达初始位置和朝向")
            self.options["initialPose"] = initial
        if data.get("samePose"):
            if not self.prior or data["samePose"] is not True:
                raise ValueError("仅原厂点云续建版本可以复用上次位姿")
            self.options["samePose"] = True
        self.prior_sha = parent.get("memorySha256")

    def grid(self):
        return self.result

    def run(self, stop):
        self.base = fingerprint(self.folder)
        reference = read_reference_map(self.folder)
        prior = (self.folder/"memory.db").read_bytes() if self.prior else b""
        if self.prior and hashlib.sha256(prior).hexdigest() != self.prior_sha:
            raise ValueError("原图 RTAB-Map 数据库摘要不一致")
        hint = self.options.get("initialPose", ())
        if self.options.get("samePose"):
            last = json.loads((self.folder/"poses.json").read_bytes())[-1]["map_T_sensor"]
            hint = (last[0][3], last[1][3], math.atan2(last[1][0], last[0][0]))
        command = ["ssh", "-T", "-o", "BatchMode=yes", "as2-edu",
                   "bash ~/as2_platform/survey-v1/run.sh", str(self.options["seconds"])]
        with tempfile.TemporaryFile() as result, tempfile.TemporaryFile() as errors:
            with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=result, stderr=errors) as proc:
                try:
                    height = json.loads((self.folder/"registration.json").read_bytes())["lidarHeight"]
                    proc.stdin.write(struct.pack("<QQd?", reference.nbytes, len(prior), height, bool(hint)))
                    if hint:
                        proc.stdin.write(struct.pack("<3d", *hint))
                    proc.stdin.write(memoryview(reference).cast("B"))
                    proc.stdin.write(prior)
                    proc.stdin.flush()
                    while proc.poll() is None:
                        if stop.wait(.15):
                            proc.terminate()
                            raise ValueError("已放弃本次采集")
                except BrokenPipeError:
                    proc.wait()
                if proc.returncode:
                    errors.seek(0)
                    detail = errors.read().decode(errors="replace").strip().splitlines()
                    raise ValueError(detail[-1][12:] if detail and detail[-1].startswith("ValueError: ")
                                     else "机载续建失败，请检查 as2-edu 连接和原厂点云服务")
            with ZipFile(result) as archive:
                self.unpack(archive)
        self.check_parent()

    def check_parent(self):
        if fingerprint(self.folder) != self.base:
            raise ValueError("采集期间原图已变化，请重新采集")

    def unpack(self, archive):
        if "grid.bin" not in archive.namelist():
            raise ValueError("机载补扫未提供 RTAB-Map 栅格，请更新续建服务")
        meta = json.loads(archive.read("result.json"))
        poses = meta.pop("frames")
        scans = []
        for row in poses:
            pose = np.asarray(row["map_T_sensor"])
            local = np.frombuffer(archive.read(f"{row['stamp_ns']}.xyz"), "<f4").reshape(-1, 3)
            # The worker stores ground-relative z, not sensor-relative z.
            scans.append(local @ pose[:3, :3].T + [*pose[:2, 3], 0])
        self.memory = archive.read("memory.db")
        self.result, self.xyz, self.poses, self.registration = merge_survey(
            self.folder, scans, poses, self.options["kind"], self.options["radius"],
            raster=archive.read("grid.bin"))
        self.stats = dict(meta, observedCells=self.registration["observedCells"],
                          memorySha256=hashlib.sha256(self.memory).hexdigest())
        self.registration.update(self.stats, topic="/utlidar/cloud_deskewed", poseTopic="/utlidar/robot_pose")
