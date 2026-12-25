"""Local setup for the default Orin. Never read or transport private key contents."""
from base64 import b64decode
from pathlib import Path
import re
import subprocess
from tempfile import NamedTemporaryFile, TemporaryDirectory
from threading import Lock

from scripts.deployment.ssh import SSH, tunnel_options, wired_bind, WiredUnavailable
from runtime.config.as2_config import local_device
from runtime.config.as2_target import directory

BOARD = "192.168.123.18"
LOCK = Lock()


def identities(folder):
    return sorted(p.stem for p in folder.glob("*.pub")
                  if re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", p.stem)
                  and p.with_suffix("").is_file() and p.is_file())


def settings():
    result = subprocess.run(["ssh.exe", "-G", "as2-edu"], capture_output=True, timeout=8)
    if result.returncode:
        raise ValueError("请检查本机 OpenSSH 和 ~/.ssh/config 的语法")
    values = {}
    for line in result.stdout.decode(errors="replace").splitlines():
        name, _, value = line.partition(" ")
        values.setdefault(name, value)
    return values


def host_key(value):
    parts = value.split()
    if len(parts) < 2 or parts[0] != "ssh-ed25519":
        raise ValueError("请输入以 ssh-ed25519 开头的机载主机公钥")
    try:
        raw = b64decode(parts[1], validate=True)
    except ValueError:
        raw = b""
    if len(raw) != 51 or not raw.startswith(b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20"):
        raise ValueError("机载主机公钥格式无效")
    return " ".join(parts[:2])


def create(folder, identity, public):
    if identity not in identities(folder):
        raise ValueError("请选择本机已有的 SSH 密钥对")
    record = f"{BOARD} {host_key(public)}"
    known = folder/"as2_edu_known_hosts"
    if known.exists():
        if record not in known.read_text().splitlines():
            raise ValueError("已有主机记录，请管理员核对 ~/.ssh/as2_edu_known_hosts")
    else:
        with known.open("x", encoding="ascii") as stream:
            stream.write(record + "\n")
    block = f"""
Host as2-edu
    HostName {BOARD}
    User unitree
    Port 22
    IdentityFile ~/.ssh/{identity}
    IdentitiesOnly yes
    UserKnownHostsFile ~/.ssh/as2_edu_known_hosts
    StrictHostKeyChecking yes
    ForwardAgent no
"""
    with (folder/"config").open("ab") as stream:
        stream.write(block.encode("ascii"))


def editable_key(folder, cfg):
    """Only edit a single, explicit IdentityFile in the dedicated host block."""
    path = folder/"config"
    if not path.is_file() or path.is_symlink():
        return None
    raw = path.read_bytes()
    blocks = list(re.finditer(rb"(?im)^Host[ \t]+as2-edu[ \t]*\r?$", raw))
    if len(blocks) != 1:
        return None
    start = blocks[0].end()
    end = re.compile(rb"(?im)^[ \t]*(?:Host|Match|Include)\b").search(raw, start)
    keys = list(re.compile(rb"(?im)^[ \t]+IdentityFile[ \t]+(~/.ssh/[\w.-]+)[ \t]*\r?$")
                .finditer(raw, start, end.start() if end else len(raw)))
    if len(keys) == 1 and keys[0][1] == cfg.get("identityfile", "").encode():
        return keys[0]


def change(folder, match, identity, previous):
    if not match or identity not in identities(folder) or match[1] != f"~/.ssh/{previous}".encode():
        raise ValueError("配置已变化，请刷新后重试")
    path = folder/"config"
    raw = match.string
    with NamedTemporaryFile(dir=folder, delete=False) as stream:
        temp = Path(stream.name)
        stream.write(raw[:match.start(1)] + f"~/.ssh/{identity}".encode() + raw[match.end(1):])
    try:
        if path.read_bytes() != raw:
            raise ValueError("配置已变化，请刷新后重试")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def save_pairing(path, key):
    # Only an authorized wired login can read the existing tunnel secret.
    # Publish a complete file without replacing another device's pairing.
    if len(key) != 32:
        raise ValueError("机载配对文件格式异常，请管理员核对无线 SSH 服务")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as folder:
        temp = Path(folder) / "ssh.key"
        temp.touch(mode=0o600, exist_ok=False)
        temp.write_bytes(key)
        try:
            path.hardlink_to(temp)
        except FileExistsError:
            if path.is_symlink() or path.read_bytes() != key:
                raise ValueError("本机已有不同的配对记录，已保留原文件。请核对默认设备") from None


def setup(action, identity="", public="", previous="", *, target=None):
    folder = Path.home()/".ssh"
    with LOCK:
        cfg = settings()
        if action == "change":
            change(folder, editable_key(folder, cfg), identity, previous)
            cfg = settings()
        if action == "create":
            if cfg["hostname"] != "as2-edu":
                raise ValueError("已有 SSH 目标，未覆盖。请刷新配置")
            create(folder, identity, public)
            cfg = settings()
    configured = cfg["hostname"] != "as2-edu"
    valid = (cfg["hostname"], cfg["user"], cfg["port"]) == (BOARD, "unitree", "22")
    key = Path(cfg.get("identityfile", "")).expanduser()
    pairing = directory("default") / "ssh.key"
    result = dict(configured=configured, valid=valid, keys=identities(folder),
                  editable=editable_key(folder, cfg) is not None,
                  host=cfg["hostname"] if configured else BOARD,
                  user=cfg["user"] if configured else "unitree",
                  port=cfg["port"] if configured else "22",
                  identity=key.name if configured else "", present=key.is_file(),
                  paired=pairing.is_file() and pairing.stat().st_size == 32,
                  deviceConfigured=bool(local_device()[1]))
    if action in ("test", "pair", "wireless"):
        if not valid:
            raise ValueError("请先核对 as2-edu 的登录地址、账号和端口")
        if action == "wireless":
            if target is None:
                raise ValueError("请先连接 AS2")
            options = [*tunnel_options(target), "-S", "none"]
        else:
            try:
                options = wired_bind()
            except (WiredUnavailable, subprocess.CalledProcessError):
                raise ValueError("找不到直连网卡，请检查网线和本机 192.168.123.x/24 地址") from None
        command = "id -un"
        if action == "pair":
            command = ('test "$(id -un)" = unitree || exit 41; '
                       'systemctl --user is-active --quiet as2-ssh.service || exit 42; '
                       'cat ~/as2_platform/config/ssh.key || exit 43')
        try:
            login = subprocess.run([SSH[0], *options, *SSH[1:-1], "-o", "ClearAllForwardings=yes",
                                    SSH[-1], command], capture_output=True, timeout=50 if action == "wireless" else 15)
        except subprocess.TimeoutExpired:
            raise ValueError("SSH 登录超时，请检查连接后重试") from None
        if action == "pair" and login.returncode in (42, 43):
            raise ValueError("机载无线 SSH 服务未就绪，请管理员检查服务和配对文件")
        if login.returncode or (action != "pair" and login.stdout.splitlines()[-1:] != [b"unitree"]):
            if b"Permission denied" in login.stderr:
                raise ValueError("登录被拒绝，请检查公钥授权及本机 SSH 代理")
            if b"host key" in login.stderr.lower():
                raise ValueError("主机身份校验失败，请联系管理员核对机载主机公钥")
            raise ValueError("未确认 SSH 登录，请检查网络和 Orin 的 SSH 服务")
        if action == "pair":
            save_pairing(pairing, login.stdout)
            result["paired"] = True
    return result
