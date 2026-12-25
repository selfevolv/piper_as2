"""Dashboard control endpoints. The browser may send empty or untyped JSON bodies."""
from contextlib import contextmanager
from time import time
from typing import Annotated

from control.teleop.as2_live import request_lease
from control.teleop.as2_shortcuts import KEYS
from fastapi import APIRouter, HTTPException, Request
from communication.http.local_http import result
from pydantic import BaseModel, Field, FiniteFloat, TypeAdapter, ValidationError
from app.standalone.server import Token, command, jog, posture

router = APIRouter()
live = APIRouter(prefix="/live")
SHORTCUT = TypeAdapter(dict[str, bool | int | str | None])


class SimulationCommand(BaseModel):
    op: str
    instance: str | None = None
    mode: str | None = None
    velocity: tuple[FiniteFloat,FiniteFloat,FiniteFloat] | None = None
    target: tuple[FiniteFloat,FiniteFloat,FiniteFloat] | None = None
    place: tuple[FiniteFloat,FiniteFloat,FiniteFloat] | None = None
    quat: tuple[FiniteFloat,FiniteFloat,FiniteFloat,FiniteFloat] | None = None
    gripper: FiniteFloat | None = Field(default=None, ge=0, le=.07)


class Enable(BaseModel, extra="forbid"):
    seat_only: bool = False


Axis = Annotated[FiniteFloat, Field(ge=-1, le=1)]


class WirelessInput(BaseModel, extra="forbid"):
    token: Token
    revision: int = Field(ge=0)
    axes: tuple[Axis, Axis, Axis, Axis]


class Attitude(BaseModel, extra="forbid"):
    pitch: FiniteFloat
    yaw: FiniteFloat


class Steer(BaseModel, extra="forbid"):
    token: Token
    revision: int
    direction: str


class Escape(BaseModel):
    mode: int
    version: int


@contextmanager
def validation_error(message):
    try:
        yield
    except ValidationError:
        raise HTTPException(400, message) from None


@router.post("/api/simulation")
def simulation(request: Request):
    with validation_error("无效仿真请求"):
        data = SimulationCommand.model_validate_json(request.state.body, strict=True)
    sim = request.app.state.server.simulation
    if data.op == "whole_body":
        return result(sim.request(data.op, data.instance, data.model_dump(exclude_none=True)))
    return result(sim.request(data.op, data.instance))


@router.post("/api/command/{action}")
def demo_command(request: Request, action: str):
    return command(request.app.state.server.control, action)


@router.post("/api/posture/{action}")
def demo_posture(request: Request, action: str):
    return posture(request.app.state.server.control, action)


@router.post("/api/jog/{action}")
def demo_jog(request: Request, action: str):
    return jog(request.app.state.server.control, action, request)


def connected(request):
    control = request.app.state.server.session.control
    if not control:
        raise HTTPException(409, "请先连接 AS2")
    return control


def permit(request):
    return request.headers.get("X-AS2-Lease", ""), request.headers.get("X-AS2-Input-Epoch", "0")


@live.post("/status")
def status(request: Request):
    control = request.app.state.server.session.control
    if not control:
        return {"connected": False}
    identity = permit(request)
    if request.headers.get("X-AS2-Reset-Input") == "1":
        control.pause(identity)
    return control.snapshot(identity[0], background=request.headers.get("X-AS2-Background") == "1")


@live.post("/pause")
def pause(request: Request):
    connected(request).pause(permit(request))
    return {}


@live.post("/disable")
def disable(request: Request):
    connected(request).disable(permit(request)[0])
    return {"armed": False}


# This fixed route must precede the action parameter and remain independent of the lease.
@live.post("/api/command/stop")
def stop(request: Request):
    session = request.app.state.server.session
    if session.navigation:
        try:
            session.navigation_action(dict(op="stop"))
        except ValueError:
            pass
    return result(connected(request).command("stop"))


def fresh_control(request):
    control = connected(request)
    stamp = request.headers.get("X-AS2-Time", "")
    if not (stamp.isascii() and stamp.isdecimal() and len(stamp) <= 16
            and -100 <= time() * 1000 - int(stamp) <= 650):
        raise HTTPException(409, "指令已过期，请重试")
    return control


ENROLLMENT_PROMPTS = {
    "test": "语音测试。",
    "start": "看镜头。",
    "left": "向左转。",
    "right": "向右转。",
    "verify": "采集完成。",
    "saved": "已保存。",
}


@live.post("/enrollment-voice/{stage}")
def enrollment_voice(request: Request, stage: str):
    # The connected tab may queue fixed prompts only. Free-form TTS remains
    # behind the normal shortcut lease, and this never acquires motion control.
    if stage not in ENROLLMENT_PROMPTS:
        raise HTTPException(400, "未知录入提示")
    session = request.app.state.server.session
    with session.lock:
        control = fresh_control(request)
        if request.headers.get("X-AS2-Tab") not in session.tabs or not control.conn.is_connected:
            raise HTTPException(409, "请先在当前页面连接 AS2")
    try:
        code = control.audio.TtsMaker(ENROLLMENT_PROMPTS[stage], 0)
    except Exception as exc:
        raise HTTPException(502, "未收到机器狗语音回执") from exc
    if code != 0:
        raise HTTPException(502, f"语音提示未确认，设备返回 {code}")
    return {"queued": True}


@live.post("/enable")
def enable(request: Request):
    session = request.app.state.server.session
    tab = request.headers.get("X-AS2-Tab")
    with validation_error("无效控制选项"):
        options = Enable.model_validate_json(request.state.body or b"{}", strict=True)
    # Serialize enabling manual control with navigation starts and tab departure.
    with session.lock:
        control = fresh_control(request)
        if session.tabs and tab not in session.tabs:
            raise HTTPException(409, "请先在当前页面连接 AS2")
        navigation = session.navigation
        if navigation:
            state = navigation.snapshot()
            if state.get("phase") in ("running", "starting", "returning", "canceling") or state.get("cancelling"):
                navigation.action(dict(op="pause"))
                raise HTTPException(409, "正在暂停巡检，待机载确认后可接管遥控")
            if state.get("pending"):
                raise HTTPException(409, "请等待机载确认导航操作")
        status, data = control.enable(seat_only=options.seat_only)
        if status == 200 and tab in session.tabs:
            session.tabs[tab] = data["lease"]
        return result((status, data))


@contextmanager
def authorized(request):
    # Check freshness in the SDK call's own worker, after any thread-pool delay.
    control = fresh_control(request)
    identity = permit(request)
    if not control.permitted(identity[0]):
        raise HTTPException(403, "真机控制已锁定")
    marker = request_lease.set(identity)
    try:
        yield control
    finally:
        request_lease.reset(marker)


@live.post("/wireless")
def wireless(request: Request):
    with authorized(request) as control:
        with validation_error("无效的四轴遥控输入"):
            data = WirelessInput.model_validate_json(request.state.body, strict=True)
        return result(control.wireless(request_lease.get(), data.token, data.revision, data.axes))


@live.post("/steer")
def steer(request: Request):
    with authorized(request) as control:
        with validation_error("无效的换向请求"):
            data = Steer.model_validate_json(request.state.body, strict=True)
        return result(control.steer(request_lease.get(), data.token, data.revision, data.direction))


@live.post("/escape")
def escape(request: Request):
    with authorized(request) as control:
        with validation_error("无效的姿态退出请求"):
            data = Escape.model_validate_json(request.state.body, strict=True)
        return result(control.escape_pose(request_lease.get(), data.mode, data.version))


@live.post("/api/shortcut/{method}")
def shortcut(request: Request, method: str):
    with authorized(request) as control:
        if method not in KEYS:
            raise HTTPException(404, "未知快捷键")
        if request.headers.get("X-AS2-Confirm") != method:
            raise HTTPException(403, "请确认本次快捷键操作")
        with validation_error("无效快捷键参数"):
            data = SHORTCUT.validate_json(request.state.body, strict=True)
        return result(control.shortcut(method, data, request_lease.get()))


@live.post("/attitude")
def attitude(request: Request):
    with authorized(request) as control:
        try:
            data = Attitude.model_validate_json(request.state.body, strict=True)
        except ValidationError as exc:
            malformed = exc.errors()[0]["type"] == "json_invalid"
            raise HTTPException(400, "无效的姿态请求" if malformed else "无效的姿态调节幅度") from None
        return result(control.attitude(data.pitch, data.yaw))


@live.post("/api/command/{action}")
def live_command(request: Request, action: str):
    with authorized(request) as control:
        return command(control, action)


@live.post("/api/posture/{action}")
def live_posture(request: Request, action: str):
    with authorized(request) as control:
        return posture(control, action)


@live.post("/api/jog/{action}")
def live_jog(request: Request, action: str):
    with authorized(request) as control:
        return jog(control, action, request)


class NavigationCommand(BaseModel, extra="forbid"):
    op: str
    tab: str | None = None
    loops: int = Field(default=1, ge=1)
    mapId: str | None = None
    waypoints: list[tuple[FiniteFloat, FiniteFloat, FiniteFloat | None]] | None = None
    returnPose: tuple[FiniteFloat, FiniteFloat, FiniteFloat] | None = None
    transform: tuple[FiniteFloat, FiniteFloat, FiniteFloat, FiniteFloat, FiniteFloat, FiniteFloat, FiniteFloat] | None = None


@router.get("/api/navigation/inspect")
def navigation_inspect(request: Request, page: int = 0, mapId: str = "", source: str = ""):
    from navigation.mission.navigation_live import NavigationSession
    session = request.app.state.server.session
    with session.lock:
        conn = session.conn
        if not conn or not conn.is_connected:
            raise HTTPException(409, "请先连接 AS2")
        if not session.navigation:
            session.navigation = NavigationSession(conn)
        navigation = session.navigation
    if not 0 <= page <= 10000 or len(mapId) > 32 or len(source) > 32:
        raise HTTPException(400, "无效的机载查询参数")
    query = dict(op="log", mapId=mapId, source=source) if source else dict(op="overview", page=page)
    try:
        return navigation.inspect(query)
    except ValueError as exc:
        raise HTTPException(503, str(exc)) from exc


@router.get("/api/navigation/state")
def navigation_state(request: Request, after: str | None = None):
    session = request.app.state.server.session
    if after is not None:
        navigation = session.navigation
        if navigation:
            navigation.wait_view(after)
        return session.navigation_action(dict(op="status"), follow=True)
    return session.navigation_action(dict(op="status"))


@router.get("/api/navigation/accumulated")
def navigation_accumulated(request: Request, id: str):
    navigation = request.app.state.server.session.navigation
    try:
        return navigation.accumulated(id) if navigation else {}
    except TimeoutError as exc:
        raise HTTPException(504, str(exc)) from exc


class PathPreview(BaseModel, extra="forbid"):
    mapId: str
    start: tuple[FiniteFloat, FiniteFloat, FiniteFloat]
    goal: tuple[FiniteFloat, FiniteFloat, FiniteFloat | None]


@router.post("/api/navigation/preview")
def navigation_preview(request: Request):
    with validation_error("无效规划点位"):
        data = PathPreview.model_validate_json(request.state.body, strict=True)
    navigation = request.app.state.server.session.navigation
    if not navigation:
        raise HTTPException(409, "请先连接 AS2")
    try:
        return navigation.preview(data.mapId, [data.start, data.goal])
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None


@router.post("/api/navigation/control")
def navigation_control(request: Request):
    from navigation.mission.navigation_live import USER_COMMANDS
    with validation_error("无效导航任务"):
        data = NavigationCommand.model_validate_json(request.state.body, strict=True)
    if data.op != "load_map" and data.op not in USER_COMMANDS:
        raise HTTPException(400, "无效导航操作")
    if data.op == "configure_frames" and data.transform is None:
        raise HTTPException(400, "请填写实测安装参数")
    if data.op == "start" and (not data.mapId or not data.waypoints):
        raise HTTPException(400, "请选择地图和巡检点")
    try:
        return request.app.state.server.session.navigation_action(
            data.model_dump(exclude_none=True, exclude={"tab"}), tab=data.tab)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None


router.include_router(live)
