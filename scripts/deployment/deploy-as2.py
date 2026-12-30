"""AS2 telemetry releases over pinned SSH or paired local WebRTC."""
import argparse
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import sys
import time
import uuid

from orin_sudo import password_input

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))
from scripts.deployment import releases
from onboard.deployment.common.release_actions import CHECK_SCRIPTS

from scripts.deployment.ssh import SSH, wired_bind as resolve_wired, tunnel_options
from scripts.deployment.artifacts import FILES, package_files
SOURCES = [
    ('HesaiTechnology-Spatial-Perception/FAST_LIO_Hesai','2783882405484c0c852eaffc3b07b26d1fff2556'),
    ('hku-mars/ikd-Tree','e2e3f4e9d3b95a9e66b1ba83dc98d4a05ed8a3c4'),
]


@lru_cache(maxsize=1)
def wired_bind():
    try:
        return resolve_wired(subprocess.check_output)
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None


def remote(script, opts=None, *, capture=False):
    result = subprocess.run([SSH[0], *(opts or wired_bind()), *SSH[1:], 'bash -se'],
                            input=('umask 077\n'+script+'\n').encode(), check=True,
                            stdout=subprocess.PIPE if capture else None)
    if capture:
        return result.stdout.decode()


def prepare_slam(via_dhcp):
    """One-time network preparation on the pinned Orin."""
    if via_dhcp:
        source = subprocess.check_output([
            shutil.which('pwsh.exe') or 'powershell.exe', '-NoProfile', '-Command',
            "Get-NetAdapter -Physical | Where-Object { $_.Status -eq 'Up' -and $_.InterfaceType -eq 6 } | "
            "ForEach-Object { Get-NetIPAddress -InterfaceIndex $_.ifIndex -AddressFamily IPv4 "
            "-AddressState Preferred -ErrorAction SilentlyContinue } | "
            "Where-Object { $_.PrefixLength -eq 24 -and $_.IPAddress -eq '192.168.3.99' } | "
            "Select-Object -ExpandProperty IPAddress"
        ], text=True).strip()
        if source != '192.168.3.99':
            raise SystemExit('Need 192.168.3.99/24 on a direct Ethernet interface.')
        opts = ['-o', 'HostName=192.168.3.4', '-o', 'BindAddress='+source]
    else:
        opts = wired_bind() + ['-o', 'HostName=192.168.123.18']
    script = (ROOT/'onboard/deployment/mapping/prepare-slam.sh').read_text(encoding='utf8')
    terminal(script, opts, sudo=True)


def terminal(script, opts=None, *, sudo=False):
    bind = opts or wired_bind()
    password = password_input() if sudo else None
    if password:
        # Never echo a password through a PTY. Only sudo may read this pipe.
        script = "sudo -S -p '' -v || exit 1\nexec </dev/null\n" + script + "\nexit $?"
    subprocess.run([SSH[0], '-T' if password else '-tt', *bind, *SSH[2:-1],
                    '-o', 'HostKeyAlias=192.168.123.18', SSH[-1],
                    'bash -c '+shlex.quote(script)], input=password, check=True)


def arm(mode='record'):
    """An SSH interruption after ARMED triggers one 120 s capture, never motion."""
    command = """cd ~/as2_platform || exit 1
if [ MODE = body ]; then grep -q body current/arm.py || exit 2; fi
umask 077
link=$(mktemp logs/link-XXXXXX) || exit 1
echo "$link.out"
nohup setsid python3 -B current/arm.py "$link" MODE </dev/null >"$link.out" 2>&1 &
while read beat; do
    echo "$beat" >>"$link"
    if grep -q ARMED "$link.out"; then echo ARMED; fi
done""".replace("MODE", mode)
    with subprocess.Popen(SSH[:-1]+wired_bind()+['-o','ServerAliveInterval=2','-o','ServerAliveCountMax=2',
                          SSH[-1],command], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True) as child:
        log = child.stdout.readline().strip()
        if not re.fullmatch(r'logs/link-[A-Za-z0-9]{6}\.out', log):
            raise RuntimeError("could not create recording session")
        print(log, flush=True)
        try:
            for i in range(230):
                if child.poll() is not None:
                    break
                child.stdin.write('beat\n')
                child.stdin.flush()
                if i == 6:
                    if child.stdout.readline().strip() != 'ARMED':
                        raise RuntimeError("arming not confirmed")
                    print("ARMED: disconnecting SSH now triggers sensor recording", flush=True)
                time.sleep(1)
            else:
                child.stdin.write('cancel\n')
                child.stdin.flush()
        except BrokenPipeError:
            pass


def validate_config(paths):
    config = ROOT / 'onboard/mapping/fastlio/fastlio.yaml'
    if config in paths:
        frozen = json.loads((ROOT / 'onboard/navigation/config/configuration.json').read_bytes())
        if hashlib.sha256(config.read_bytes()).hexdigest() != frozen['fastlio_sha256']:
            raise ValueError('FAST-LIO parameters differ from the frozen navigation release')


def scp(paths, release, opts):
    subprocess.run(['scp.exe','-q',*(opts or wired_bind()),'-o','BatchMode=yes','-o','StrictHostKeyChecking=yes',
                    *paths,'as2-edu:as2_platform/'+release+'/'],check=True)


def upload(paths, release, opts=None):
    validate_config(paths)
    checks = releases.manifest(paths)
    scp(paths, release, opts)
    return f"sha256sum -c - <<'EOF'\n{checks}EOF"


def install_storage():
    release = "storage-" + uuid.uuid4().hex[:12]
    files = package_files("storage")
    install_paired("storage", release, files)


def install_ssh(target=None):
    from scripts.setup.setup_kcp import build
    build()
    files = package_files("ssh")
    install_paired("ssh", "ssh-" + uuid.uuid4().hex[:12], files, target)


def pairing_options(target):
    return [*wired_bind(), "-o", "HostKeyAlias=" + target.alias] if target else None


def install_deployer(target=None):
    # Provision only via the existing pinned wired SSH identity.
    opts = pairing_options(target)
    remote("cd ~/as2_platform && mkdir -p config logs && systemctl --user show-environment >/dev/null", opts)
    pair_key("deploy", target)
    if remote("systemctl --user is-active as2-ssh.service || true", opts, capture=True).strip() != "active":
        install_ssh(target)
    else:
        pair_key("ssh", target)


def pair_key(service, device=None):
    opts = pairing_options(device)
    remote(f"""cd ~/as2_platform
if ! test -e config/{service}.key; then
    python3 -c 'import secrets; open("config/{service}.key","xb").write(secrets.token_bytes(32))'
fi
chmod 600 config/{service}.key""", opts)
    # Use the pinned host only. Never print the pairing key or send it to the browser.
    key = subprocess.check_output(SSH[:-1]+(opts or wired_bind())+[SSH[-1], f'cat ~/as2_platform/config/{service}.key'])
    if len(key) != 32:
        raise ValueError(f"Invalid {service} pairing key")
    target = (device.folder if device else Path.home()/".config/as2") / f"{service}.key"
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if target.exists() and target.read_bytes() != key:
        raise ValueError("This computer is already paired with another device")
    if not target.exists():
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
            tmp.write(key)
        Path(tmp.name).replace(target)


def tracked_upload(files, release, token, opts=None, pair=None, target=None):
    try:
        if pair:
            pair_key(pair, target)
        return upload(files, release, opts)
    except (Exception, SystemExit):
        releases.transfer_failed(remote, opts, token, reason="Pairing or upload failed")
        raise


def install_paired(service, release, files, target=None):
    opts = pairing_options(target)
    token = uuid.uuid4().hex
    remote(f"""cd ~/as2_platform
test -d recordings && test -d logs || exit 1
{releases.begin(service, release, token, releases.manifest(files), None)}
mkdir -p config
mkdir {release}
""", opts)
    checks = tracked_upload(files, release, token, opts, pair=service, target=target)
    remote(f"""cd ~/as2_platform/{release}
{releases.verify_step(token)}
{checks}
mark install
bash env.sh {service}-check
systemctl --user show-environment >/dev/null""", opts)
    remote(f"""cd ~/as2_platform
{releases.tracking(token)}
exec > >(tee -a "$base.log") 2>&1
trap 'rc=$?; mark finish "$rc"' EXIT
ln -s {release} {release}.next
mv -Tf {release}.next {service}-current
install -Dm644 {service}-current/as2-{service}.service "$HOME/.config/systemd/user/as2-{service}.service"
systemctl --user daemon-reload
systemctl --user enable as2-{service}.service
mark activate
systemctl --user restart as2-{service}.service
sleep 3
systemctl --user is-active as2-{service}.service""", opts)


def install_cbf_preview(wireless=False):
    files = package_files("cbf")
    publish("cbf", files, wireless)


def install_slam(opts=None):
    release = 'slam-' + uuid.uuid4().hex[:12]
    files = package_files("slam")
    token = uuid.uuid4().hex
    remote(f"""cd ~/as2_platform
{releases.begin("slam", release, token, releases.manifest(files), opts)}
test -x static-map/bin/python && test -r config/navigation-frames.json || exit 1
command -v cmake >/dev/null
test -x ros2_ws/install/fast_lio/lib/fast_lio/fastlio_mapping
test -d maps && test -d logs && test -d recordings
systemctl --user show-environment >/dev/null
command -v systemctl >/dev/null
mkdir {release}""", opts)
    checks = tracked_upload(files, release, token, opts)
    remote(f"""cd ~/as2_platform/{release}
{releases.verify_step(token)}
{checks}
mark install
{CHECK_SCRIPTS}
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --parallel 2
cp build/worker ./worker
if test -x build/camera_clock; then cp build/camera_clock ./camera_clock; fi
bash env.sh slam-check
sed -i 's/\\r$//' as2-onboard.service
mark activate
""", opts)
    # Without a PTY, sudo's timestamp is tied to the invoking shell's PID.
    # Replace that shell in place and keep the logger in a separate process.
    try:
        terminal(f"""set -eo pipefail
cd ~/as2_platform/{release}
if [[ -t 0 ]]; then sudo -v; fi
exec bash activate-slam.sh > >(tee -a ../logs/{release}.install ../logs/deploy-{token}.log) 2>&1""", opts, sudo=True)
    except subprocess.CalledProcessError as exc:
        if exc.returncode != 255:
            finish_slam(token, opts, exc.returncode)
        raise
    finish_slam(token, opts, 0)


def finish_slam(token, opts, code):
    remote(f"""cd ~/as2_platform
{releases.tracking(token)}
mark finish {code}
{releases.status_script(token)}""", opts)


def publish(action, paths=(), wireless=False):
    validate_config(paths)
    opts = tunnel_options() if wireless else None
    return releases.publish(action, paths, opts, remote, scp)


def stage_lio():
    """Send the two pinned Git trees only. No Jetson internet or sudo needed."""
    cache = ROOT/'.cache/fast-lio-as2'
    with tempfile.TemporaryDirectory() as tmp:
        paths = []
        for i, ((repo,rev),source) in enumerate(zip(SOURCES,[cache,cache/'include/ikd-Tree'])):
            if not (source/'.git').exists():
                source = Path(tmp)/str(i)
                subprocess.run(['git','init','-q',source],check=True)
                subprocess.run(['git','-C',source,'fetch','--depth=1',
                                'https://github.com/'+repo+'.git',rev],check=True)
            out = Path(tmp)/('source%d.tar.gz'%i)
            args = ['git','-C',source,'archive','--format=tar.gz','-o',out,rev]
            if i==0:
                args += ['CMakeLists.txt','package.xml','LICENSE','THIRD_PARTY_NOTICES.md',
                         'include','src','msg','tools','config','launch','rviz']
            subprocess.run(args,check=True)
            paths.append(out)
        stage = 'releases/src-'+uuid.uuid4().hex[:12]
        remote(f'cd ~/as2_platform && test ! -e ros2_ws/src/fast_lio && mkdir {stage} || exit 1')
        checks = upload(paths, stage)
        remote(f"""cd ~/as2_platform/{stage}
{checks}
mkdir lio
tar -mxzf source0.tar.gz -C lio
mkdir -p lio/include/ikd-Tree
tar -mxzf source1.tar.gz -C lio/include/ikd-Tree
test ! -e ../../ros2_ws/src/fast_lio
mv -T lio ../../ros2_ws/src/fast_lio
""")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['install-ssh','install-deployer','prepare-slam','install-storage','install-cbf-preview','install-slam','verify-slam','inspect-sensors','install','status','rollback','record','idle','arm','arm-body','arm-paced','arm-paced-body','paced','paced-body','body','pair','imu','cloud','lio-idle','stage-lio','build-lio','logs'])
    parser.add_argument('--via-dhcp', action='store_true', help='Prepare via the previous Orin DHCP address')
    parser.add_argument('--wireless', action='store_true', help='Use pinned SSH over the paired local WebRTC tunnel')
    parser.add_argument('--device', help='Named AS2 profile for wired SSH pairing')
    parser.add_argument('--seconds',type=int,default=30)
    a = parser.parse_args()
    if not 5 <= a.seconds <= 120:
        parser.error('duration must be 5..120 seconds')
    cd = 'cd ~/as2_platform\n'
    if a.via_dhcp and a.action != 'prepare-slam':
        parser.error('--via-dhcp only applies to prepare-slam')
    if a.wireless and a.action not in ('install-slam','verify-slam','install','install-cbf-preview','status','rollback'):
        parser.error('Wireless supports install-slam, verify-slam, install, install-cbf-preview, status and rollback')
    target = None
    if a.device is not None:
        if a.action not in ('install-ssh', 'install-deployer') or a.device == "default":
            parser.error('--device requires a named profile and install-ssh or install-deployer')
        sys.path.insert(0, str(ROOT/"workstation"))
        from runtime.config.as2_target import configured
        target = configured(a.device)
    if a.action == 'install-ssh':
        install_ssh(target)
    elif a.action == 'install-deployer':
        install_deployer(target)
    elif a.action == 'prepare-slam':
        prepare_slam(a.via_dhcp)
    elif a.action == 'install-storage':
        install_storage()
    elif a.action == 'install-cbf-preview':
        install_cbf_preview(a.wireless)
    elif a.action == 'install-slam':
        install_slam(tunnel_options() if a.wireless else None)
    elif a.action == 'verify-slam':
        terminal((ROOT/'onboard/deployment/mapping/verify-slam.sh').read_text(encoding='utf8'),
                 tunnel_options() if a.wireless else None)
    elif a.action == 'inspect-sensors':
        remote((ROOT/'onboard/deployment/common/inspect-sensors.sh').read_text())
    elif a.action == 'install':
        publish("install", package_files("install"), a.wireless)
    elif a.action in ('arm', 'arm-body', 'arm-paced', 'arm-paced-body'):
        arm(a.action[4:] if a.action != 'arm' else 'record')
    elif a.action == 'status' and a.wireless:
        publish("status", wireless=True)
    elif a.action == 'status':
        publish("status")
        remote(cd+'readlink current; free -m; df -h .; timedatectl show -p NTPSynchronized; du -sh recordings; ls -t logs/*.json | head')
    elif a.action == 'logs':
        remote(cd+'ls -t logs/*.json | grep -v "^logs/deploy-" | head -6 | xargs -r -n1 python3 -c \'import json,sys; print(json.load(open(sys.argv[1]))["report"])\'')
    elif a.action == 'rollback':
        publish("rollback", wireless=a.wireless)
    elif a.action == 'stage-lio':
        stage_lio()
    elif a.action == 'build-lio':
        remote(cd+'bash current/build-lio.sh')
    else:
        remote(cd+f'bash current/env.sh {a.action} {a.seconds}')


if __name__ == '__main__':
    main()
