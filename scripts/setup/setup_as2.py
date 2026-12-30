"""Install AS2 workbench components without starting services or connecting to a robot."""

import argparse
import os
import shutil
import subprocess
from pathlib import Path

if __package__:
    from . import setup_kcp
else:
    import setup_kcp

BASE = Path(__file__).resolve().parents[2]
SDK = "814556d15970dd2ecf1c9984e845ca02ab07e206"
ENVIRONMENTS = {
    "webrtc": (".venvs/webrtc", "3.12"),
    "dds": (".venvs/dds310", "3.10"),
    "sim": (".venvs/sim", "3.12"),
}
INTERPRETER = "Scripts/python.exe" if os.name == "nt" else "bin/python"
NPM = "npm.cmd" if os.name == "nt" else "npm"


def check_tools(component):
    tools = [] if component == "ui" else ["uv"]
    if component in ("workbench", "ui"):
        tools.extend(("node", NPM))
    if component == "dds":
        tools.append("git")
    missing = [tool for tool in tools if not shutil.which(tool)]
    if missing:
        raise SystemExit(f"Missing tools on PATH for {component}: {', '.join(missing)}. See README.md.")
    if component in ("workbench", "webrtc"):
        setup_kcp.check_toolchain()


def run(*cmd):
    subprocess.run(cmd, cwd=BASE, check=True)


def setup_ui():
    npm = shutil.which(NPM) or NPM
    run(npm, "--prefix", "dependencies/node", "ci", "--no-audit", "--no-fund", "--cache", str(BASE / ".cache/npm"))
    run(npm, "--prefix", "dependencies/node", "run", "build")


def install(name):
    folder, version = ENVIRONMENTS["sim" if name == "scenes" else name]
    venv = BASE / folder
    python = venv / INTERPRETER
    cache = {"dds": "uv-sensors", "webrtc": "uv"}.get(name, "uv-sim")
    os.environ["UV_CACHE_DIR"] = str(BASE / ".cache" / cache)
    if name == "dds":
        os.environ["UV_PYTHON_INSTALL_DIR"] = str(BASE / ".cache/python-sensors")
    if not python.exists():
        if name == "scenes":
            raise SystemExit("Run python scripts/setup/setup_as2.py sim first")
        run("uv", "venv", "--no-project", "--relocatable", "--python", version, str(venv))
    target = ["--target", ".cache/sim-scenes/packages"] if name == "scenes" else []
    run("uv", "pip", "install", "--python", str(python), *target, "-r", f"dependencies/python/{name}.txt")
    if name == "dds":
        setup_sdk(python)
    if name == "webrtc":
        setup_kcp.build()


def setup_sdk(python):
    sdk = BASE / ".cache/sdk2py"
    if not sdk.exists():
        run(
            "git",
            "clone",
            "--filter=blob:none",
            "--no-checkout",
            "https://github.com/unitreerobotics/unitree_sdk2_python.git",
            str(sdk),
        )
        run("git", "-C", str(sdk), "checkout", "--detach", SDK)
    if subprocess.check_output(["git", "-C", str(sdk), "rev-parse", "HEAD"], text=True).strip() != SDK:
        raise SystemExit(
            "The local SDK checkout has a different revision. Preserve it and restore the pinned checkout."
        )
    run(
        str(python),
        "-c",
        "import sys;sys.path.insert(0,'workstation');import communication.dds.schema;print('AS2 DDS ready')",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("component", nargs="?", default="workbench",
                        choices=["workbench", "ui", *ENVIRONMENTS, "scenes"],
                        help="workbench installs WebRTC, UI and DDS. Models and PCL are separate.")
    parser.add_argument("--check", action="store_true", help="Check required commands without installing anything.")
    args = parser.parse_args()
    component = args.component
    check_tools(component)
    if args.check:
        print(f"{component}: required commands found")
        return
    if component == "workbench":
        install("webrtc")
        setup_ui()
        install("dds")
    elif component == "ui":
        setup_ui()
    else:
        install(component)


if __name__ == "__main__":
    main()
