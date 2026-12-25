"""Build the same verified release over either pinned SSH transport."""
import hashlib
import json
from pathlib import Path
import re
import uuid

from onboard.deployment.common import release_actions as actions

LINKS = {"nav": "navigation-current", "install": "current", "cbf": "cbf-preview-current"}
# Display name, systemd unit stem, release link, expected main program.
MODULES = {
    "nav": ("导航", "navigation", LINKS["nav"], "navigation.py"),
    "slam": ("建图", "onboard", "onboard-current", "slam.py"),
    "cbf": ("CBF 预览", "cbf-preview", LINKS["cbf"], "cbf_preview.py"),
    "install": ("采集脚本", "", LINKS["install"], ""),
    "ssh": ("无线 SSH", "ssh", "ssh-current", "ssh_service.py"),
    "storage": ("数据传输", "storage", "storage-current", "storage_service.py"),
    "bridge": ("域桥", "domain-bridge", "", ""),
    "inspect": ("机载诊断", "inspect", "", ""),
    "rtab": ("RTAB 采集", "rtab-capture", "", ""),
}

ROLLBACK = {"nav-rollback": actions.NAV_ROLLBACK, "rollback": actions.ROLLBACK}


def credentials(folder=None):
    path = (folder or Path.home() / ".config/as2") / "deploy.key"
    if not path.is_file() or path.stat().st_size != 32:
        raise SystemExit("Pair this computer first: deploy-as2.py install-deployer (wired SSH)")
    # Sent only on pinned SSH stdin. The deployment key never goes in argv or logs.
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return (f"echo '{digest}  config/deploy.key' | sha256sum --status -c - "
            "|| { echo 'Deployment pairing mismatch' >&2; exit 1; }")


def manifest(paths):
    names = set()
    lines = []
    for path in paths:
        if path.name in names or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", path.name):
            raise ValueError("Invalid or duplicate release filename")
        names.add(path.name)
        lines.append(hashlib.sha256(path.read_bytes()).hexdigest() + "  " + path.name + "\n")
    return "".join(lines)


def stage_files(remote, scp, opts, action, paths, release, token, auth):
    checks = manifest(paths)
    stage = ".upload-" + token
    link = LINKS[action]
    bootstrap = "mkdir -p ~/as2_platform" if action == "install" and not auth else ""
    setup = ""
    if action == "install":
        setup = """test "$(uname -m)" = aarch64
test -f /opt/ros/foxy/setup.bash
mkdir -p ros2_ws/src releases logs maps recordings config models"""
    missing = remote(f"""{bootstrap}
cd ~/as2_platform
{auth}
{begin(action, release, token, checks, opts)}
{setup}
mkdir {stage}
while read -r digest name; do
    file="{link}/$name"
    if [[ -f $file && ! -L $file ]] && echo "$digest  $file" | sha256sum --status -c -; then
        cp --reflink=auto "$file" "{stage}/$name"
    else
        echo "$name"
    fi
done <<'FILES'
{checks}FILES""", opts, capture=True).splitlines()
    files = {p.name: p for p in paths}
    print(f"Uploading {len(missing)}/{len(files)} files", flush=True)
    if missing:
        try:
            scp([files[name] for name in missing], stage, opts)
        except Exception:
            transfer_failed(remote, opts, token, auth)
            raise
    verify = f"""while read -r digest name; do
    test ! -L "$name"
    echo "$digest  $name" | sha256sum --quiet -c -
done <<'FILES'
{checks}FILES"""
    promote = f"""cd {stage}
{verify}
cd ..
mv -T {stage} {release}
cd {release}"""
    if action == "nav":
        # An existing immutable release may be retried, never overwritten.
        promote = f"""if [[ -d {release} && ! -L {release} ]]; then
    cd {release}
    {verify}
    cd ..
    rm -r -- {stage}
    cd {release}
    if [[ . -ef ../navigation-current ]]; then
        bash verify-navigation.sh
        if [[ -f as2-lifecycle.service ]]; then systemctl --user is-active as2-lifecycle.service; fi
        systemctl --user is-active as2-navigation.service
        exit 0
    fi
else
    {promote}
fi"""
    steps = {"nav": actions.NAV, "install": actions.install(release), "cbf": actions.cbf(release)}
    return promote + "\nmark install\n" + steps[action] + f'\ntest "$HOME/as2_platform/{link}" -ef "$HOME/as2_platform/{release}"'


def source(name):
    return Path(__file__).with_name(name + ".py").read_text(encoding="utf8")


def status_script(token=None, offset=None):
    if token is not None and not re.fullmatch("[a-f0-9]{32}", token):
        raise ValueError("Invalid deployment task")
    if offset is not None and (type(offset) is not int or offset < 0):
        raise ValueError("Invalid history offset")
    return f"""python3 -IB - <<'PY'
{source("release_history")}
print(json.dumps(report(Path.cwd(), {LINKS!r}, {token!r}, {offset!r})))
PY"""


STATUS = status_script()


def tracking(token, job=None):
    # The same recorder runs in foreground SSH scripts and in the detached unit.
    # Only the transfer metadata is embedded. Never include SSH or sudo input.
    return f"""base="$HOME/as2_platform/logs/deploy-{token}"
mark() {{
python3 -IB - "$@" <<'RECORDER'
{source("orin_probe")}
{source("release_history")}
import sys
phase, *args = sys.argv[1:]
record(Path.home()/"as2_platform", "{token}", phase,
       {job!r} if phase == "upload" else None, *args)
RECORDER
}}"""


def begin(action, release, token, checks, opts):
    from scripts.deployment.artifacts import package_files

    module = {"rollback": "install", "nav-rollback": "nav"}.get(action, action)
    _, stem, link, entry = MODULES[module]
    hashes = {line[66:]: line[:64] for line in checks.splitlines()}
    names = [p.name for p in package_files(module)] if action == "rollback" else []
    item = dict(link=link, entry=entry, unit=f"as2-{stem}.service" if stem else "", names=names)
    job = dict(action=action, module=module, release=release, service=item, hashes=hashes,
               transport="wireless" if opts else "wired")
    print(f"Task {token} ({action})", flush=True)
    return f"""mkdir -p logs
{tracking(token, job)}
mark upload
trap 'rc=$?; if ((rc)); then mark finish "$rc"; fi' EXIT
exec 2>>"$base.log" """


def verify_step(token):
    return f"""{tracking(token)}
exec > >(tee -a "$base.log") 2>&1
trap 'rc=$?; if ((rc)); then mark finish "$rc"; fi' EXIT
mark verify"""


def transfer_failed(remote, opts, token, auth="", reason="SCP upload failed"):
    # Best effort before submission only. Never overwrite a submitted job if
    # the client loses the connection while waiting for systemd.
    from contextlib import suppress
    with suppress(Exception):
        remote(f"""cd ~/as2_platform
{auth}
{tracking(token)}
mark finish 1 '{reason}'""", opts)


def detached(token, script):
    # No --pipe: systemd owns the job after SSH disconnects. The fixed unit
    # serializes commits; concurrent uploads have independent task files.
    return f"""base="$PWD/logs/deploy-{token}"
set -C
cat > "$base.sh" <<'JOB'
set -e
umask 077
cd "$HOME/as2_platform"
{tracking(token)}
exec >>"$base.log" 2>&1
trap 'rc=$?; mark finish "$rc"' EXIT
rm -- "$base.sh"
mark verify
{script}
JOB
set +C
rc=0
systemd-run --user --quiet --wait --collect --unit=as2-release --property=NoNewPrivileges=yes /bin/bash "$base.sh" 2>>"$base.log" || rc=$?
if [[ -f "$base.sh" && $rc != 0 ]]; then
    {tracking(token)}
    mark finish "$rc"
fi
{status_script(token)}
exit "$rc" """


def publish(action, paths, opts, remote, scp):
    auth = credentials() if opts else ""
    prefix = f"cd ~/as2_platform\n{auth}\n"
    if action == "status":
        return remote(prefix + STATUS, opts)
    token = uuid.uuid4().hex
    if action in ROLLBACK:
        prefix += begin(action, None, token, "", opts) + "\ntrap - EXIT\n"
        script = "mark install\n" + ROLLBACK[action]
    else:
        if action == "nav":
            raw = (paths[0].parent / "SHA256SUMS").read_bytes()
            release = "nav-" + hashlib.sha256(raw).hexdigest()[:16]
            if paths[0].parent.name != release:
                raise ValueError("Navigation release identity mismatch")
        else:
            release = {"install": "releases/", "cbf": "cbf-preview-"}[action] + token[:12]
        script = stage_files(remote, scp, opts, action, paths, release, token, auth)
    print(f"Submitting {action}. Check orin.py task {token}" + (" --wireless" if opts else ""), flush=True)
    remote(prefix + detached(token, script), opts)
