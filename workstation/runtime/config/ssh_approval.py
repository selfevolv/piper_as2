"""Confirm one enrollment on the AS2 connection where it was reviewed."""
import secrets
import subprocess

from runtime.config.ssh_enrollment import approve, fingerprint, parse_request, suite
from scripts.deployment.ssh import SSH, tunnel_options

# Only the canonical public key travels on stdin. Preserve existing key restrictions.
AUTHORIZE = r"""
import fcntl, os, pathlib, pwd, sys
if pwd.getpwuid(os.getuid()).pw_name != "unitree":
    sys.exit("Unexpected SSH account")
host = pathlib.Path("/etc/ssh/ssh_host_ed25519_key.pub").read_text().strip()
key = sys.stdin.buffer.read().strip()
folder = pathlib.Path.home() / ".ssh"
folder.mkdir(mode=0o700, exist_ok=True)
os.umask(0o077)
with (folder / "authorized_keys").open("a+b") as file:
    fcntl.flock(file, fcntl.LOCK_EX)
    file.seek(0)
    old = file.read()
    for line in old.splitlines():
        if key.split()[1] in line.split():
            if line.split()[:2] != key.split():
                sys.exit("Existing key has restrictions or is commented out. Review authorized_keys.")
            break
    else:
        file.write((b"\n" if old and not old.endswith(b"\n") else b"") + key + b"\n")
        file.flush()
print(host)
"""


class Approval:
    def __init__(self, target, code):
        if target.name != "default":
            raise ValueError("目前仅支持向默认 AS2 授权，请核对连接设备")
        suite()
        code = "".join(code.split())
        try:
            self.recipient, self.login = parse_request(code)
        except ValueError:
            raise ValueError("申请码无效，请从新电脑完整复制") from None
        self.target = target
        self.fingerprint = fingerprint(code)
        self.token = secrets.token_urlsafe()

    def grant(self):
        secret = (self.target.folder / "ssh.key").read_bytes()
        if len(secret) != 32:
            raise ValueError("请核对本机 SSH 配对记录")
        options = ["-S", "none", "-o", "ClearAllForwardings=yes", "-o", "HostKeyAlgorithms=ssh-ed25519"]
        remote = "systemctl --user is-active --quiet as2-ssh.service && python3 -c '" + AUTHORIZE + "'"
        result = subprocess.run([SSH[0], *tunnel_options(self.target), *options, *SSH[1:], remote],
                                input=self.login.encode("ascii"), capture_output=True)
        if b"Existing key has restrictions" in result.stderr:
            raise ValueError("该公钥已有受限或已注释记录，请核对机载 authorized_keys")
        if result.returncode or not result.stdout.strip():
            raise ValueError("未确认授权结果，请核对无线 SSH 登录和机载公钥记录。可重新核对并重试")
        host = result.stdout.decode("utf-8").strip().splitlines()[-1]
        return approve(self.recipient, self.login, host, secret)
