"""Install RoboStack once on the Linux filesystem of the AS2 WSL distribution."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tarfile
import tempfile
import zipfile
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
CACHE = HERE.parents[1] / ".cache/ros-lab"
MAMBA = CACHE / "bin/micromamba"
TOOL_SHA = "701f39c06f8e6a670a0e186c8479b9e5c0502a2f0cda6cef65d83bdd2875e8bd"
ARCHIVE = "https://conda.anaconda.org/conda-forge/linux-64/micromamba-2.10.0-0.tar.bz2"
ARCHIVE_SHA = "9a97976244929bbae28fb1fae504e74a3e7e6d1932870e3a03321f01b7fbd07b"
STORE = Path.home() / ".local/share/as2-ros"
PHYSICS = "https://files.pythonhosted.org/packages/08/ae/6da9129134a395c1688c18b259e81b43680678c4d5b0d50f88ac7ff2319c/mujoco_core-4.1.0-cp314-cp314-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl"
WHEEL_SHA = "7ff4f41c12f26242c47528cac6a9debe672d313da327a006018f2d09afc7aa31"


def check(path, expected):
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != expected:
            raise ValueError(f"digest mismatch for {path.name}")


def obtain(url, sha, path, fetch):
    if not path.is_file():
        if not fetch:
            raise FileNotFoundError(f"missing {path.name}, run prepare.py --fetch")
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            local = Path(tmp)/"package"
            with urlopen(url, timeout=120) as res, local.open("xb") as stream:
                shutil.copyfileobj(res, stream)
            check(local, sha)
            if not path.exists():
                local.rename(path)
    check(path, sha)


def complete(ros):
    commands = ("bin/python", "lib/nav2_map_server/map_server",
                "lib/nav2_planner/planner_server", "lib/nav2_controller/controller_server",
                "lib/nav2_bt_navigator/bt_navigator", "lib/nav2_behaviors/behavior_server",
                "lib/nav2_collision_monitor/collision_monitor", "lib/nav2_velocity_smoother/velocity_smoother",
                "lib/nav2_route/route_server")
    trees = ros/"share/nav2_bt_navigator/behavior_trees"
    if not all((trees/name).is_file() for name in (
            "navigate_to_pose_w_replanning_and_recovery.xml",
            "navigate_w_routing_global_planning_and_control_w_recovery.xml")):
        return False
    if not all((ros/"lib"/name).is_file() for name in (
            "libmppi_controller.so", "libnav2_smac_planner_lattice.so")):
        return False
    packages = ros/"lib/python3.14/site-packages"
    return (all((ros/name).is_file() and os.access(ros/name, os.X_OK) for name in commands)
            and all((packages/name).is_dir() for name in ("mujoco", "rclpy", "nav2_msgs")))


def ready(store, fingerprint):
    active = store / "current"
    if not active.is_symlink():
        return False
    prefix = active.resolve()
    return (prefix.parent == store.resolve() and prefix.name.startswith("env-")
            and (prefix/"lock").is_file() and (prefix/"lock").read_text() == fingerprint
            and complete(prefix/"ros"))


def prepare(fetch):
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        raise RuntimeError("requires Linux x86_64 (WSL2 Ubuntu)")
    import fcntl
    STORE.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (STORE/"prepare.lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        lock = HERE / "lyrical-linux-64.lock"
        store = STORE/"lyrical"
        store.mkdir(exist_ok=True, mode=0o700)
        fingerprint = hashlib.sha256(lock.read_bytes()+WHEEL_SHA.encode()).hexdigest()
        if ready(store, fingerprint):
            print(f"Reusing persistent Lyrical environment", (store/"current").resolve())
            return
        install(fetch, fingerprint, store, lock)


def install(fetch, fingerprint, store, lock):
    CACHE.mkdir(parents=True, exist_ok=True)
    if fetch and shutil.disk_usage(CACHE).free < 3*2**30:
        raise RuntimeError("need 3 GiB free for downloads and reserve")
    if not MAMBA.exists():
        archive = CACHE/"mamba.tar.bz2"
        obtain(ARCHIVE, ARCHIVE_SHA, archive, fetch)
        MAMBA.parent.mkdir(exist_ok=True)
        with tarfile.open(archive) as tar, MAMBA.open("xb") as f:
            shutil.copyfileobj(tar.extractfile("bin/micromamba"), f)
        MAMBA.chmod(0o755)
    check(MAMBA, TOOL_SHA)
    if min(shutil.disk_usage(STORE).free, shutil.disk_usage(CACHE).free) < 6*2**30:
        raise RuntimeError("need 6 GiB free for a new persistent ROS environment")

    def archive(line):
        url, sha = line.split("#")
        if not re.fullmatch(r"https://conda\.anaconda\.org/(conda-forge|robostack-lyrical)/"
                            r"(linux-64|noarch)/[A-Za-z0-9._+!-]+\.(conda|tar\.bz2)", url):
            raise ValueError("invalid package URL")
        path = Path("pkgs/https")/url.removeprefix("https://")
        file = CACHE/"flat"/path
        obtain(url, sha, file, fetch)
        return path, file, url, sha

    wheel = CACHE / PHYSICS.rsplit("/", 1)[1]
    obtain(PHYSICS, WHEEL_SHA, wheel, fetch)
    with ThreadPoolExecutor(max_workers=5) as pool:
        archives = list(pool.map(archive, lock.read_text().splitlines()[1:]))
    prefix = Path(tempfile.mkdtemp(prefix="env-", dir=store))
    print(f"Installing persistent Lyrical environment", prefix, flush=True)
    link = store / ("."+prefix.name)
    try:
        # Keep cache extraction out of the multi-archive transaction. This
        # micromamba version crashed in its worker threads even at 24 packages.
        env = dict(os.environ, HOME=str(prefix), TMPDIR=str(prefix), MAMBA_ROOT_PREFIX=str(prefix))
        tool = prefix/"micromamba"
        shutil.copyfile(MAMBA, tool)
        check(tool, TOOL_SHA)
        tool.chmod(0o700)
        def extract(item):
            path, file, url, sha = item
            dest = prefix/path
            dest.parent.mkdir(exist_ok=True, parents=True)
            unpacked = dest.with_name(dest.name.removesuffix(".conda").removesuffix(".tar.bz2"))
            shutil.copyfile(file, dest)
            check(dest, sha)
            subprocess.run(["prlimit", "--core=1:1", "--", tool, "package", "extract", "--no-rc",
                            "-q", dest, unpacked], env=env, check=True)
            info = unpacked/"info"
            meta = json.loads((info/"index.json").read_text())
            meta.update(channel=path.parts[-3], url=url, fn=file.name, sha256=sha,
                        size=dest.stat().st_size, build_string=meta["build"])
            (info/"repodata_record.json").write_text(json.dumps(meta))
            dest.unlink()
            dest.symlink_to(file)

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(extract, archives))
        subprocess.run(["prlimit", "--core=1:1", "--", tool, "create", "--offline", "--no-rc",
                        "--no-pyc", "-y", "-q", "--file", lock, "-p", prefix/"ros"], env=env, check=True)
        with zipfile.ZipFile(wheel) as whl:
            whl.extractall(prefix/"ros/lib/python3.14/site-packages")
        ros = prefix/"ros"
        if not complete(ros):
            raise RuntimeError("incomplete ROS installation")
        subprocess.run([ros/"bin/python", "-I", "-c",
                        "import rclpy, sensor_msgs, nav2_msgs, tf2_ros, mujoco, numpy, yaml"],
                       env=dict(env, LD_LIBRARY_PATH=str(ros/"lib")), check=True)
        (prefix/"lock").write_text(fingerprint)
        link.symlink_to(prefix.name)
        link.replace(store/"current")
    except BaseException:
        # Only this invocation's private mkdtemp directory. Never follow archive symlinks.
        link.unlink(missing_ok=True)
        if (store/"current").resolve() != prefix:
            shutil.rmtree(prefix)
        raise


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--fetch", action="store_true", help="download missing locked packages")
    p.add_argument("--lyrical", action="store_true", help=argparse.SUPPRESS)
    args = p.parse_args()
    prepare(args.fetch)
