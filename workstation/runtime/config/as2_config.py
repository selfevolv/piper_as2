"""Read project-local AS2 settings without exporting secrets to child processes."""
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from ipaddress import IPv4Address, IPv4Network

from dotenv import dotenv_values, set_key
from runtime.config.runtime_config import ROOT

ENV_FILE = ROOT / ".env"
LAN = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def cloud_account():
    try:
        env = dotenv_values(ENV_FILE, encoding="utf-8-sig", interpolate=False)
    except (OSError, UnicodeError):
        return None
    region = (env.get("UNITREE_CLOUD_REGION") or "").strip()
    email = (env.get("UNITREE_CLOUD_EMAIL") or "").strip()
    password = env.get("UNITREE_CLOUD_PASSWORD") or ""
    if region in ("cn", "global") and re.fullmatch(r"[^@\s]+@[^@\s]+", email) and password:
        return dict(region=region, email=email, password=password)


def cloud_status():
    account = cloud_account()
    if not account:
        return {"configured": False}
    user, domain = account["email"].split("@")
    return dict(configured=True, region=account["region"], email=user[0]+"***@"+domain)


def local_device(path=None, *, wired=False):
    # Re-read at connection time. Never populate browser fields with the key.
    try:
        values = dotenv_values(path or ENV_FILE, encoding="utf-8-sig", interpolate=False)
        field = "UNITREE_WIRED_IP" if wired else "UNITREE_ROBOT_IP"
        ip = IPv4Address(values.get(field) or "")
    except (OSError, ValueError):
        return "", ""
    if not any(ip in network for network in LAN):
        return "", ""
    key = (values.get("UNITREE_AES_KEY") or "").strip()
    return str(ip), key if re.fullmatch(r"[a-fA-F0-9]{32}", key) else ""


def key_for_ip(ip, *, wired=False):
    configured, key = local_device(wired=wired)
    return key if configured == ip else ""


def manual_cbf_ip():
    return dotenv_values(ENV_FILE, encoding="utf-8-sig", interpolate=False).get("AS2_MANUAL_CBF_IP")


_address_lock = Lock()


def lan_source():
    return dotenv_values(ENV_FILE, encoding="utf-8-sig", interpolate=False).get("AS2_LAN_SOURCE") or ""


def update_address(previous, address, source):
    """Readdress the same paired robot. Preserve unrelated settings and credentials."""
    if not any(IPv4Address(address) in net for net in LAN):
        raise ValueError("请填写局域网 IPv4 地址")
    if source:
        IPv4Address(source)
    with _address_lock:
        raw = ENV_FILE.read_bytes()
        current, key = local_device()
        if not key or current != previous:
            raise ValueError("默认设备配置已变更或缺少密钥，请刷新后重试")
        changes = {"UNITREE_ROBOT_IP": address, "AS2_LAN_SOURCE": source}
        if manual_cbf_ip() == current:
            changes["AS2_MANUAL_CBF_IP"] = address
        encoding = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
        with NamedTemporaryFile(dir=ENV_FILE.parent, delete=False) as tmp:
            path = Path(tmp.name)
        try:
            path.write_bytes(raw)
            for name, value in changes.items():
                set_key(path, name, value, quote_mode="never", encoding=encoding)
            if local_device(path) != (address, key) or raw != ENV_FILE.read_bytes():
                raise ValueError("配置已变化，请重新检查")
            path.replace(ENV_FILE)
        finally:
            path.unlink(missing_ok=True)
