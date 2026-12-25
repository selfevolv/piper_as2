"""Read project-local AS2 settings without exporting secrets to child processes."""
import re
from ipaddress import IPv4Address, IPv4Network

from dotenv import dotenv_values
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
