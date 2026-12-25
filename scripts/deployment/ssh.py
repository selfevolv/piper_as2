"""Pinned OpenSSH settings shared by deployment and read-only inspection."""
from ipaddress import IPv4Address
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[2]
SSH = ['ssh.exe','-T','-o','StrictHostKeyChecking=yes','-o','BatchMode=yes',
       '-o','ForwardAgent=no','-o','ConnectTimeout=6','as2-edu']


class WiredUnavailable(RuntimeError):
    """No direct Ethernet path to the configured Orin."""


def wired_address(check_output=subprocess.check_output, *, inspect=False):
    return check_output([
        shutil.which('pwsh.exe') or 'powershell.exe', '-NoProfile', '-File', str(ROOT/'scripts/communication/as2-ssh.ps1'), '-ResolveOnly'
    ] + (['-Inspect'] if inspect else []), text=True, timeout=15).strip()


def wired_bind(check_output=subprocess.check_output):
    address = wired_address(check_output)
    if not address:
        raise WiredUnavailable('No AS2 Ethernet address. Check the cable and IPv4 settings.')
    return ['-o', 'BindAddress=' + str(IPv4Address(address))]


def tunnel_options(target=None):
    python = ROOT / ".venvs/webrtc/Scripts/python.exe"
    proxy = ROOT / "scripts/communication/ssh_proxy.py"
    args = f" --target {target.name} {target.ip} {target.identity}" if target else ""
    if target and target.relay_port:
        args = f" --session {target.name} {target.relay_port} {target.identity}"
    alias = target.alias if target else "192.168.123.18"
    return ['-o', 'ConnectTimeout=40', '-o', f'ProxyCommand="{python}" "{proxy}"{args}',
            '-o', 'HostKeyAlias=' + alias]
