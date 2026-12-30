"""Optional LAN signaling for the Quest browser. Install the offline page once over USB."""
import argparse
import asyncio
import base64
import json
import secrets
import socket
import subprocess
import sys
import threading
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
from time import monotonic, sleep

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import httpx
import uvicorn
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from starlette.applications import Starlette
from starlette.requests import ClientDisconnect
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route

from communication.quest.assets import FILES, HEADERS, PAGE
from communication.http.local_http import LocalServer, read_body
from runtime.config.runtime_config import ROOT

PORT = 8792
ORIGIN = f"http://127.0.0.1:{PORT}"
PROFILE = ROOT / ".cache/android/quest-link.json"
ASSETS = {**FILES, "/link.js": (PAGE / "link.js", "text/javascript")}


def private_address(raw):
    address = IPv4Address(raw)
    if not any(address in IPv4Network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise ValueError("Select a private IPv4 address on the Quest LAN.")
    return str(address)


class Installer(LocalServer):
    """USB loopback only. No enrollment route exists on the LAN listener."""
    def __init__(self, profile, port=PORT):
        self.ticket = secrets.token_urlsafe(32)
        self.complete = threading.Event()
        self.version = secrets.token_hex(12)
        endpoint = f"http://{profile['pc']}:{PORT}"
        headers = dict(HEADERS)
        headers["Content-Security-Policy"] += f"; connect-src 'self' {endpoint}; worker-src 'self';"

        def setup(request):
            return HTMLResponse('<meta charset="utf-8"><title>AS2</title><link rel="icon" href="/icon.svg">'
                                '<p id="result">正在保存无线驾驶页…</p>'
                                '<script src="/install.js" type="module"></script>')

        def worker(request):
            prelude = f"const version = 'quest-{self.version}', assets = {json.dumps(list(ASSETS))}\n"
            return Response(prelude + (PAGE / "offline.js").read_text(encoding="utf-8"),
                            media_type="text/javascript")

        def enroll(request):
            if not secrets.compare_digest(request.state.body, self.ticket.encode()):
                return Response(status_code=403)
            if request.url.path == "/done":
                self.complete.set()
                return JSONResponse({})
            return JSONResponse(dict(endpoint=endpoint, key=profile["key"], version=self.version))

        files = {**ASSETS, "/install.js": (PAGE / "install.js", "text/javascript")}
        routes = [Route("/setup", setup), Route("/offline.js", worker),
                  Route("/enroll", enroll, methods=["POST"]), Route("/done", enroll, methods=["POST"])]
        super().__init__(port, routes, files=files, headers=headers, ready_route=False)


def signaling(profile, quest_port=8791):
    """One authenticated operation. No dashboard proxy, credentials or page assets."""
    cipher = AESGCM(base64.b64decode(profile["key"], validate=True))
    host = f"{profile['pc']}:{PORT}"
    origin = f"http://127.0.0.1:{quest_port}"
    headers = {"Access-Control-Allow-Origin": ORIGIN, "Cache-Control": "no-store"}
    used = {}

    async def exchange(request):
        if (request.client.host != profile["quest"] or request.headers.getlist("host") != [host]
                or request.headers.getlist("origin") != [ORIGIN] or request.url.query):
            return Response(status_code=403)
        if request.method == "OPTIONS":
            return Response(status_code=204, headers={**headers, "Access-Control-Allow-Methods": "POST",
                                                       "Access-Control-Allow-Private-Network": "true"})
        try:
            raw = await asyncio.wait_for(read_body(request, 65536 + 28), 3)
            nonce = raw[:12]
            message = cipher.decrypt(nonce, raw[12:], b"AS2-Quest-1")
        except (ClientDisconnect, TimeoutError, ValueError, InvalidTag):
            return Response(status_code=403)
        now = monotonic()
        while used and next(iter(used.values())) < now:
            del used[next(iter(used))]
        if nonce in used:
            return Response(status_code=409)
        used[nonce] = now + 60
        try:
            async with httpx.AsyncClient(trust_env=False, timeout=2) as client:
                response = await client.post(origin + "/pair", content=message, headers={
                    "Origin": origin, "Content-Type": "application/json"})
        except httpx.HTTPError:
            return Response(status_code=503, headers=headers)
        if response.status_code != 200:
            return Response(status_code=400, headers=headers)
        iv = secrets.token_bytes(12)
        reply = cipher.encrypt(iv, response.content, b"AS2-PC-1" + nonce)
        return Response(iv + reply, headers=headers, media_type="application/octet-stream")

    app = Starlette(routes=[Route("/pair", exchange, methods=["POST", "OPTIONS"])])
    app.router.redirect_slashes = False
    return app


def install(adb, serial):
    def run(*args):
        result = subprocess.run([adb, "-s", serial, *args], capture_output=True, timeout=15)
        if result.returncode:
            raise RuntimeError("Quest USB command failed. Check authorization and the active USB cable.")
        return result.stdout.decode().strip()

    if (not serial.isalnum() or run("shell", "getprop", "ro.serialno") != serial
            or run("shell", "getprop", "ro.product.model") != "Quest 3"):
        raise RuntimeError("Expected an authorized USB Quest 3.")
    if f"tcp:{PORT} " in run("reverse", "--list"):
        raise RuntimeError("Quest port 8792 already in use. Existing forwarding was left untouched.")
    addresses = run("shell", "ip", "-4", "addr", "show", "wlan0").split()
    if "inet" not in addresses:
        raise RuntimeError("Connect the Quest to the trusted Wi-Fi first.")
    quest = private_address(addresses[addresses.index("inet") + 1].split("/")[0])
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
        route.connect((quest, PORT))
        pc = private_address(route.getsockname()[0])
    # Do not replace a working key if a previous relay is still running.
    if pc == quest:
        raise RuntimeError("Quest and PC addresses must differ.")
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind((pc, PORT))
    except OSError:
        raise RuntimeError("无法绑定配对地址。请先关闭旧的无线配对服务，再执行安装。") from None
    profile = dict(pc=pc, quest=quest, key=base64.b64encode(AESGCM.generate_key(bit_length=256)).decode())
    PROFILE.parent.mkdir(parents=True, exist_ok=True)
    with Installer(profile) as app:
        worker = threading.Thread(target=app.runner.run, kwargs={"sockets": [app.socket]}, daemon=True)
        worker.start()
        try:
            deadline = monotonic() + 10
            while not app.runner.started:
                if not worker.is_alive() or monotonic() > deadline:
                    raise RuntimeError("Could not start the USB installer.")
                sleep(.05)
            port = f"tcp:{PORT}"
            run("reverse", "--no-rebind", port, port)
            try:
                run("shell", "am", "start", "-a", "android.intent.action.VIEW", "-d",
                    f"{ORIGIN}/setup#{app.ticket}")
                print("Keep the Quest browser awake for offline installation.", flush=True)
                if not app.complete.wait(120):
                    raise RuntimeError("Offline installation incomplete. Check the headset and retry.")
                tmp = PROFILE.with_suffix(".tmp")
                tmp.write_text(json.dumps(profile), encoding="utf-8")
                tmp.replace(PROFILE)
                sleep(.5)
            finally:
                run("reverse", "--remove", port)
        finally:
            app.runner.should_exit = True
            worker.join(8)
    print(f"Installed {ORIGIN}/. Temporary USB forwarding removed.", flush=True)


def load_profile(path):
    if not path.is_file():
        raise ValueError("尚未配对。请连接 USB 并运行 start-quest-link.ps1 -Install。")
    try:
        profile = json.loads(path.read_text(encoding="utf-8"))
        pc, quest, key = (profile[k] for k in ("pc", "quest", "key"))
        if not all(isinstance(v, str) for v in (pc, quest, key)):
            raise ValueError()
        if private_address(pc) == private_address(quest) or len(base64.b64decode(key, validate=True)) != 32:
            raise ValueError()
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        raise ValueError("配对资料无效，请通过 USB 重新运行 start-quest-link.ps1 -Install。") from None
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind((pc, 0))
    except OSError:
        raise ValueError(f"本机未找到配对地址 {pc}。请恢复原局域网和地址，"
                         "或在可信私有网络用 USB 重新安装并核对防火墙规则。") from None
    return profile


def check_desktop(port=8791):
    origin = f"http://127.0.0.1:{port}"
    try:
        # Reading an offer does not claim it. Never print the SDP.
        with httpx.Client(trust_env=False, timeout=2) as client:
            reply = client.post(origin + "/pair", json={}, headers={"Origin": origin})
            reply.raise_for_status()
            offer = reply.json()
            if offer == {}:
                return "工作台 VR 服务已启动，等待电脑选择「VR 控制」或已有连接。"
            if isinstance(offer, dict) and set(offer) == {"id", "sdp"}:
                return "工作台正在等待 Quest 3 配对。"
    except (httpx.HTTPError, ValueError):
        pass
    raise ValueError("本机 VR 服务未就绪。请先运行 start-as2.ps1 -VR。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--install", nargs=2, metavar=("ADB", "USB_SERIAL"))
    action.add_argument("--check", action="store_true", help="Check local pairing prerequisites and exit.")
    args = parser.parse_args()
    try:
        if args.install:
            install(*args.install)
        profile = load_profile(PROFILE)
        pc, quest = profile["pc"], profile["quest"]
        if args.check:
            print(f"配对地址 {quest} -> {pc}:{PORT}。工作台 Python {Path(sys._base_executable).resolve()}")
            print(check_desktop())
            print("仅完成本机检查。请启动无线配对服务，在头显确认网络可达和实时画面。")
            return
    except (ValueError, RuntimeError, OSError) as exc:
        parser.error(str(exc))
    except subprocess.TimeoutExpired:
        parser.error("USB 调试超时。请保持头显亮屏并检查授权。")
    print(f"AS2 pairing only: {quest} -> {pc}:{PORT}. Open {ORIGIN}/ on the Quest.", flush=True)
    uvicorn.run(signaling(profile), host=pc, port=PORT, ws="none", proxy_headers=False,
                access_log=False, server_header=False, timeout_keep_alive=4, limit_concurrency=16)


if __name__ == "__main__":
    main()
