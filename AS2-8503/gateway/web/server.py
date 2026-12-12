#!/usr/bin/env python3
"""Run AS2 controls or the read-only camera service on the onboard computer."""

import argparse
import json
import re
import signal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from as2_camera import CAMERA_FRAME, CAMERA_PORT, Camera, CameraUnavailable
from as2_control import ACTIONS, JOGS, Control
from as2_page import ASSETS, HTML, PAGE, PAGE_HEADERS, WEB_DIR, render_page


PHASES = ("tap", "start", "renew", "stop")
TOKEN = re.compile(r"[A-Za-z0-9_-]{8,80}")


class LocalHandler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(3)
        super().setup()

    def reply(self, status, content_type, content):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in PAGE_HEADERS.items():
            self.send_header(name, value)
        self.end_headers()
        try:
            self.wfile.write(content)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def json(self, status, result):
        self.reply(status, "application/json; charset=utf-8", json.dumps(result, ensure_ascii=False).encode())

    def valid_host(self):
        return self.headers.get("Host") in self.server.allowed_hosts


class CameraHandler(LocalHandler):
    def log_message(self, *args):
        pass

    def end_headers(self):
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        super().end_headers()

    def do_GET(self):
        if not self.valid_host():
            self.json(403, {"error": "仅允许通过本机端口访问"})
        elif self.path != CAMERA_FRAME:
            self.json(404, {"error": "页面不存在"})
        else:
            try:
                frame = self.server.camera.frame()
            except CameraUnavailable as error:
                self.json(503, {"error": str(error)})
            else:
                self.reply(200, "image/jpeg", frame)


class Handler(LocalHandler):
    def do_GET(self):
        if not self.valid_host():
            self.json(403, {"error": "仅允许通过本机端口访问"})
        elif self.path == "/":
            self.send_response(302)
            self.send_header("Location", PAGE)
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif self.path == "/api/status":
            self.json(*self.server.control.status())
        elif self.path == PAGE:
            self.reply(200, HTML, render_page(PAGE))
        elif self.path == "/favicon.ico":
            self.reply(204, "image/x-icon", b"")
        elif self.path in ASSETS:
            name, content_type = ASSETS[self.path]
            self.reply(200, content_type, (WEB_DIR / name).read_bytes())
        else:
            self.json(404, {"error": "页面不存在"})

    def do_POST(self):
        if not self.valid_host() or self.headers.get("Origin") != "http://" + self.headers.get("Host", ""):
            self.json(403, {"error": "控制请求必须来自机械狗页面"})
            return
        prefix, _, action = self.path.rpartition("/")
        if prefix == "/api/command" and (action in ACTIONS or action == "stop"):
            self.json(*self.server.control.command(action))
        elif prefix == "/api/posture" and action in ("stand-up", "stand-down"):
            self.json(*self.server.control.command(action))
        elif prefix == "/api/jog" and (action in JOGS or action == "stop"):
            self.jog(action)
        else:
            self.json(404, {"error": "未知动作指令"})

    def jog(self, action):
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 256 or self.headers.get_content_type() != "application/json":
                raise ValueError("size or type")
            body = json.loads(self.rfile.read(size))
            phase = body["phase"]
            token = body["token"]
            if phase not in PHASES or not isinstance(token, str) or not TOKEN.fullmatch(token):
                raise ValueError("phase or token")
            if action == "stop" and phase != "stop":
                raise ValueError("stop phase")
        except (ValueError, KeyError, TypeError, TimeoutError):
            self.json(400, {"error": "无效的移动按键请求"})
            return
        self.json(*self.server.control.jog(action, phase, token))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interface", required=True, help="Onboard DDS interface")
    parser.add_argument("--port", type=int)
    parser.add_argument("--camera-only", action="store_true", help="Only serve read-only front camera frames")
    args = parser.parse_args()
    def stop_server(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop_server)
    default_port = CAMERA_PORT if args.camera_only else 8766
    port = args.port if args.port is not None else default_port
    handler = CameraHandler if args.camera_only else Handler
    with ThreadingHTTPServer(("127.0.0.1", port), handler) as server:
        host = "127.0.0.1:{}".format(server.server_port)
        origin = "http://" + host
        server.allowed_hosts = {host, "localhost:{}".format(server.server_port)}
        if args.camera_only:
            server.camera = Camera(args.interface)
            print("AS2 front camera: " + origin + CAMERA_FRAME, flush=True)
        else:
            server.control = Control(args.interface)
            print("AS2 web control: " + origin + PAGE, flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if not args.camera_only:
                server.control.close()


if __name__ == "__main__":
    main()
