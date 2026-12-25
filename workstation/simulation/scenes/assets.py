"""Verify pinned Unitree sources before passing any files to MuJoCo."""
import json
from pathlib import Path
from shutil import copyfileobj

from data.library.file_digest import sha256
from runtime.config.runtime_config import ROOT as ROOT
from runtime.config.runtime_config import SENSOR_CACHE

CACHE = SENSOR_CACHE / "as2_model"
MANIFEST = json.loads(Path(__file__).with_name("as2-model.json").read_text())
REV = MANIFEST["revision"]
BASE = f"https://raw.githubusercontent.com/unitreerobotics/unitree_ros/{REV}/"


def url(name):
    prefix = "" if name == "LICENSE" else "robots/as2_description/"
    if name.endswith(".STL"):
        prefix += "meshes/"
    elif name.endswith(".urdf"):
        prefix += "urdf/"
    return BASE + prefix + name


def verified(path, digest):
    with path.open("rb") as stream:
        return sha256(stream) == digest


def verify(folder=CACHE):
    bad = []
    for name, digest in MANIFEST["sha256"].items():
        path = folder / name
        if not path.is_file() or not verified(path, digest):
            bad.append(name)
    if bad:
        raise ValueError("模型缺失或 SHA-256 不符：" + ", ".join(bad) +
                         "。请运行 python scripts/setup/setup-as2-sim.py --fetch")


def fetch(folder=CACHE):
    from tempfile import TemporaryDirectory
    from urllib.request import urlopen

    folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder) as stage:
        for name, digest in MANIFEST["sha256"].items():
            file = folder / name
            if file.exists():
                if verified(file, digest):
                    continue
                raise ValueError(f"{name} 校验失败，请先备份并移出冲突文件")
            tmp = Path(stage) / name
            with urlopen(url(name), timeout=45) as response, tmp.open("xb") as output:
                copyfileobj(response, output)
            if not verified(tmp, digest):
                raise ValueError(f"下载校验失败：{name}")
        for file in Path(stage).iterdir():
            file.rename(folder / file.name)
    verify(folder)
