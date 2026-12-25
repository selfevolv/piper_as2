"""Install native PCL for local mapping after DDS setup. No system packages are changed."""
import asyncio
import os
import subprocess
import sys
from pathlib import Path

base = Path(__file__).resolve().parents[2]
os.chdir(base)
cache = base / ".cache"
windows = os.name == "nt"
python = base / ".venvs/dds310" / ("Scripts/python.exe" if windows else "bin/python")
if not python.exists():
    raise SystemExit("Run python scripts/setup/setup_as2.py dds first")
if sys.argv[1:] != ["--build"]:
    os.environ["UV_CACHE_DIR"] = str(cache / "uv-sensors")
    deps = ["pybind11==3.1.0", "setuptools==84.2.1"]
    if windows:
        deps.append("py-rattler==0.30.0")
    subprocess.run(["uv", "pip", "install", "--python", python, *deps], check=True)
    subprocess.run([python, __file__, "--build"], check=True)
    subprocess.run([python, "-c", "from mapping.registration.local_map import pcl; pcl()"], cwd=base / "workstation", check=True)
    raise SystemExit()

from pybind11.setup_helpers import Pybind11Extension
from setuptools import setup


async def install_pcl(prefix):
    from rattler import Gateway, install, solve

    deps = cache / "pcl-deps"
    deps.mkdir(exist_ok=True)
    records = await solve(["conda-forge"], ["pcl ==1.15.1 headless_hdfad353_17"], gateway=Gateway(cache_dir=deps))
    await install(records, prefix, cache_dir=deps, execute_link_scripts=False)


if windows:
    prefix = cache / "pcl/Library"
    if not (prefix / "lib/pcl_registration.lib").exists():
        asyncio.run(install_pcl(prefix.parent))
    inc = prefix / "include"
    flags = dict(include_dirs=[str(inc), str(inc / "pcl-1.15"), str(inc / "eigen3")],
                 library_dirs=[str(prefix / "lib")],
                 libraries=["pcl_" + lib for lib in "common filters registration segmentation kdtree search sample_consensus features octree".split()],
                 define_macros=[("BOOST_ALL_NO_LIB", "1"), ("NOMINMAX", "1")],
                 extra_compile_args=["/utf-8", "/arch:AVX", "/GL-", "/permissive-"])
else:
    def pkg(flag):
        return subprocess.check_output(["pkg-config", flag, "pcl_filters", "pcl_registration", "pcl_segmentation"], text=True).split()

    flags = dict(extra_compile_args=pkg("--cflags"), extra_link_args=pkg("--libs"))

extension = Pybind11Extension("_as2pcl", ["workstation/mapping/registration/pcl.cpp"], cxx_std=17, **flags)
setup(name="as2-pcl", version="1", packages=[], ext_modules=[extension],
      script_args=["build_ext", "--build-temp", ".cache/pcl-build", "--build-lib", ".cache/pcl/python"])
