#!/usr/bin/env python3
"""Run AS2 controls or the read-only camera service on the onboard computer."""

# Also support launching this service directly by filename.
if not __package__:
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import argparse
import signal
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from runtime.config.runtime_config import CAMERA_PORT, CONTROL_PORT
from communication.http.local_http import LocalServer, json_body, result

from perception.camera.as2_camera import CAMERA_FRAME, Camera, CameraUnavailable
from control.teleop.as2_control import Control
from app.dashboard.as2_page import PAGE, PAGE_HEADERS, workspace


Token = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{8,80}$")]


class Jog(BaseModel):
    phase: Literal["tap", "start", "renew", "stop"]
    token: Token
    # Validate after checking phase. A bad speed must never suppress a stop.
    profile: object = "fine"
    speeds: object = None


def camera_frame(camera):
    try:
        return Response(camera.frame(), media_type="image/jpeg")
    except CameraUnavailable as exc:
        raise HTTPException(503, str(exc)) from None


def command(control, action):
    if action != "stop" and action not in control.actions:
        raise HTTPException(404, "未知动作指令")
    return result(control.command(action))


def posture(control, action):
    if action not in ("stand-up", "stand-down"):
        raise HTTPException(404, "未知动作指令")
    return result(control.command(action))


def jog(control, action, request):
    if action != "stop" and action not in control.jogs:
        raise HTTPException(404, "未知动作指令")
    try:
        body = json_body(request, Jog)
        if action == "stop" and body.phase != "stop":
            raise ValueError("stop phase")
        selection = body.model_fields_set & {"speeds", "profile"}
        if body.phase == "renew" and selection:
            raise ValueError("speed is fixed until release")
        if body.phase != "stop" and "speeds" in selection:
            if "profile" in selection or not isinstance(body.speeds, list):
                raise ValueError("expected a single speed vector")
    except ValueError:
        raise HTTPException(400, "无效的移动按键请求") from None
    if body.phase != "stop" and body.speeds is not None:
        return result(control.jog(action, body.phase, body.token, speeds=body.speeds))
    return result(control.jog(action, body.phase, body.token, body.profile))


def make_control_server(port, *, camera_only=False):
    if camera_only:
        routes = [Route(CAMERA_FRAME, lambda req: camera_frame(req.app.state.server.camera))]
        return LocalServer(port, routes, headers=PAGE_HEADERS | {"Cross-Origin-Resource-Policy": "same-origin"})

    return LocalServer(port, [
        Route("/", lambda _: RedirectResponse(PAGE, 302)),
        Route(PAGE, workspace),
        Route("/api/ui", lambda _: JSONResponse({"entry": "onboard", "dashboard": False})),
        Route("/favicon.ico", lambda _: Response(status_code=204, media_type="image/x-icon")),
        Route("/api/status", lambda req: result(req.app.state.server.control.status())),
        Route("/api/command/{action}", methods=["POST"],
              endpoint=lambda r: command(r.app.state.server.control, r.path_params["action"])),
        Route("/api/posture/{action}", methods=["POST"],
              endpoint=lambda r: posture(r.app.state.server.control, r.path_params["action"])),
        Route("/api/jog/{action}", methods=["POST"],
              endpoint=lambda r: jog(r.app.state.server.control, r.path_params["action"], r)),
    ], assets=True, headers=PAGE_HEADERS)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interface", required=True, help="Onboard DDS interface")
    parser.add_argument("--port", type=int)
    parser.add_argument("--camera-only", action="store_true", help="Only serve read-only front camera frames")
    args = parser.parse_args()
    def stop_server(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop_server)
    default_port = CAMERA_PORT if args.camera_only else CONTROL_PORT
    port = args.port if args.port is not None else default_port
    with make_control_server(port, camera_only=args.camera_only) as server:
        if args.camera_only:
            server.camera = Camera(args.interface)
            server.serve("AS2 front camera:", CAMERA_FRAME)
        else:
            server.control = Control(args.interface)
            server.cleanup.callback(server.control.close)
            server.serve("AS2 web control:", PAGE)


if __name__ == "__main__":
    main()
