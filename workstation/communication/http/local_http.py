"""ASGI transport shared by the loopback tools and both isolated Python runtimes."""
import asyncio
import os
import signal
import socket
import sys
import threading
from contextlib import ExitStack, asynccontextmanager, suppress

import httpx
import uvicorn
from app.dashboard.as2_page import Bundles, DIST
from starlette.applications import Starlette
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.requests import ClientDisconnect, Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route, WebSocketRoute

CONNECTION_HEADERS = {"Cross-Origin-Resource-Policy": "same-origin", "Referrer-Policy": "no-referrer"}


def loopback(port, path, payload=None, timeout=2, *, content_type="application/json"):
    """Relay JSON or opaque control bytes to a fixed local service."""
    origin = f"http://127.0.0.1:{port}"
    headers = {"Origin": origin}
    if content_type:
        headers["Content-Type"] = content_type
    try:
        with httpx.Client(trust_env=False, timeout=timeout) as client:
            response = client.request("GET" if payload is None else "POST", origin + path,
                                      content=payload, headers=headers)
            return response.status_code, response.headers, response.content
    except httpx.TimeoutException as exc:
        raise TimeoutError("本机服务超时") from exc
    except httpx.HTTPError as exc:
        raise OSError("本机服务未响应") from exc


def result(pair):
    status, data = pair
    return JSONResponse(data, status)


def cloud(request, payload, topic, frame, sequence, tag):
    headers = {"X-Cloud-Topic": topic, "X-Cloud-Frame": frame, "X-Cloud-Sequence": str(sequence),
               "X-Cloud-State": "live", "ETag": tag}
    if request.headers.get("if-none-match") == tag:
        return Response(status_code=304, headers=headers)
    return Response(payload, media_type="application/octet-stream", headers=headers)


def json_body(request, model):
    if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
        raise ValueError("需要本机 JSON 请求")
    validate = getattr(model, "model_validate_json", None) or model.validate_json
    return validate(request.state.body, strict=True)


def body_limit(path):
    if path in ("/api/vr/pair", "/pair"):
        return 65536
    if path == "/api/orin/ssh":
        return 2048
    if path == "/api/archive":
        return 8 * 1024**2
    if path in ("/resources", "/sensors/resources", "/patrols", "/sensors/patrols", "/activities", "/sensors/activities"):
        return 1024**2
    if path in ("/rtc", "/sensors/rtc"):
        return 524288
    if path in ("/api/control", "/api/navigation/control", "/api/navigation/preview"):
        return 1024**2
    if path.startswith("/live/api/shortcut/"):
        return 2048
    if path.startswith("/sensors/") or path in ("/start", "/stop", "/select", "/record", "/finish", "/maps/action", "/slam"):
        return 1024
    return 512 if path in ("/check", "/status", "/disconnect", "/snapshot") else 256


async def read_body(request, limit):
    headers = request.headers
    if "transfer-encoding" in headers or len(headers.getlist("content-length")) > 1:
        raise ValueError("ambiguous body length")
    unique = [key for key in headers if key == "content-type" or key.startswith("x-as2-")]
    if len(unique) != len(set(unique)):
        raise ValueError("ambiguous control header")
    raw = headers.get("content-length", "0")
    if not raw.isascii() or not raw.isdecimal() or len(raw) > len(str(limit)) or int(raw) > limit:
        raise ValueError("invalid body length")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > int(raw):
            raise ValueError("oversized request")
        data.extend(chunk)
    if len(data) != int(raw):
        raise ValueError("invalid request size")
    return bytes(data)


class Loopback:
    def __init__(self, app, server, headers):
        self.app, self.server = app, server
        self.headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", **headers}

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)

        async def respond(message):
            if message["type"] == "http.response.start":
                target = MutableHeaders(scope=message)
                for k, v in self.headers.items():
                    target.setdefault(k, v)
            await send(message)

        headers = Headers(scope=scope)
        host = headers.get("host", "")
        allowed = headers.getlist("host") == [host] and host in self.server.allowed_hosts
        origin = headers.getlist("origin") == ["http://" + host]
        if scope["type"] == "websocket":
            if not allowed or not origin or scope["query_string"]:
                return await send({"type": "websocket.close", "code": 1008})
        elif scope["method"] == "POST":
            if scope["path"] in ("/resources/upload", "/sensors/resources/upload"):
                length = headers.get("content-length", "")
                if not allowed or not origin:
                    return await JSONResponse({}, 403)(scope, receive, respond)
                if ("transfer-encoding" in headers or headers.getlist("content-length") != [length]
                        or not length.isdecimal() or len(length) > 13 or not int(length)):
                    return await JSONResponse({}, 400)(scope, receive, respond)
                return await self.app(scope, receive, respond)
            # Drain small requests before returning an error, including on Windows.
            request = Request(scope, receive)
            try:
                request.state.body = await asyncio.wait_for(read_body(request, body_limit(scope["path"])), 3)
            except (asyncio.TimeoutError, ClientDisconnect, ValueError):
                return await JSONResponse({"error": "无效请求"}, 400)(scope, receive, respond)
            allowed = allowed and origin
            if allowed and (scope["query_string"] or b"%" in scope.get("raw_path", b"")):
                return await JSONResponse({}, 404)(scope, receive, respond)
        if not allowed:
            return await JSONResponse({"error": "仅允许本机控制台操作"}, 403)(scope, receive, respond)
        await self.app(scope, receive, respond)


async def http_error(request, exc):
    if exc.status_code in (404, 405) and exc.detail in ("Not Found", "Method Not Allowed"):
        return JSONResponse({}, 404)
    return JSONResponse({"error": exc.detail}, exc.status_code)


def asset(path, mime):
    def response(request):
        if not path.is_file():
            raise HTTPException(404)
        return FileResponse(path, media_type=mime)

    return response


def ready(request):
    ok = not request.app.state.server.runner.should_exit
    return JSONResponse({"ready": ok, "pid": os.getpid(), "parent": os.getppid()}, 200 if ok else 503)


class LocalServer:
    """Bind before announcing readiness. Serve sync SDK calls on Starlette worker threads."""
    def __init__(self, port, routes, *, files=None, assets=False, headers=None, ready_route=True, **options):
        self.cleanup = ExitStack()
        with ExitStack() as startup:
            startup.callback(self.cleanup.close)
            self.socket = socket.create_server(("127.0.0.1", port))
            self.cleanup.callback(self.socket.close)
            self.server_port = self.socket.getsockname()[1]
            self.allowed_hosts = {f"{host}:{self.server_port}" for host in ("127.0.0.1", "localhost")}
            self.configure(**options)

            static = [Route(url, asset(*spec)) for url, spec in (files or {}).items()]
            if assets and (DIST / "assets").is_dir():
                static.append(Mount("/assets", app=Bundles(directory=DIST / "assets")))
            health = [Route("/health/ready", ready)] if ready_route else []
            self.app = self.create_app(
                routes=[*static, *routes, *health],
                exception_handlers={HTTPException: http_error},
                middleware=[Middleware(Loopback, server=self, headers=headers or {})],
                lifespan=self.lifespan,
            )
            self.app.router.redirect_slashes = False
            self.app.state.server = self
            ws = "websockets-sansio" if any(isinstance(r, WebSocketRoute) for r in routes) else "none"
            # On Windows Proactor may skip connection_lost after a browser resets a socket.
            # Only the local HTTP server uses this loop. Workers use independent subprocess pipes.
            loop = "asyncio:SelectorEventLoop" if sys.platform == "win32" else "auto"
            config = uvicorn.Config(self.app, loop=loop, ws=ws, ws_max_size=1048576, ws_per_message_deflate=False,
                                    log_config=None, access_log=False, server_header=False, proxy_headers=False,
                                    lifespan="on", timeout_graceful_shutdown=5)
            self.runner = uvicorn.Server(config)
            startup.pop_all()

    def configure(self):
        pass

    create_app = Starlette

    @asynccontextmanager
    async def lifespan(self, app):
        with self.cleanup:
            yield

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.cleanup.close()

    def serve(self, name, path="/", *, stop_file=None, managed=False):
        if sys.platform == "win32":
            # Uvicorn replays the signal after shutdown. Treat Ctrl+Break like Ctrl+C.
            signal.signal(signal.SIGBREAK, signal.default_int_handler)
        if managed:
            def watch_parent():
                # The only writer is the parent. EOF also covers an abnormal exit.
                os.read(sys.stdin.fileno(), 1)
                self.runner.should_exit = True

            threading.Thread(target=watch_parent, daemon=True).start()
        elif stop_file is not None:
            async def check_stop():
                if stop_file.exists():
                    self.runner.should_exit = True

            self.runner.config.callback_notify = check_stop
            self.runner.config.timeout_notify = 1
        print(f"{name} http://127.0.0.1:{self.server_port}{path}", flush=True)
        with suppress(KeyboardInterrupt):
            self.runner.run(sockets=[self.socket])
            if not self.runner.started:
                raise RuntimeError("ASGI startup failed")
