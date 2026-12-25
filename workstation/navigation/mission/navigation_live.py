"""Nav2 requests over the existing AS2 WebRTC uSLAM channel."""
from communication.webrtc.topics import USLAM_COMMAND, USLAM_REPORT
import base64
import hashlib
import json
import math
import struct
import uuid
import zlib
from threading import RLock, Condition, Event, Thread
from time import monotonic

MOTION_COMMANDS = ("start", "resume", "return")
USER_COMMANDS = (*MOTION_COMMANDS, "pause", "stop", "configure_frames", "relocalize",
                 "retry_navigation", "unload_map")
MAP_CHUNK_BYTES = 8192
# One history pull can span multiple reports. Expiry only releases the browser request.
HISTORY_TRANSFER_SECONDS = 10


def navigation_note(data):
    runtime = data.get("runtime") or {}
    error = data.get("error") or data.get("frameCalibrationError") or runtime.get("message")
    if error == "Controller patience exceeded":
        return "局部控制器持续无法生成有效速度，任务已中止。请在「机载诊断、地图与日志」查看 controller_server 日志。"
    if error or data.get("available"):
        return error or ""
    phase = data.get("phase")
    if phase == "uploading":
        return "正在向机载电脑传输地图"
    if phase == "loading":
        return "机载导航正在加载地图"
    if runtime.get("phase") == "recovering":
        return runtime.get("error") or "正在恢复机载导航服务"
    if runtime.get("phase") == "error" and runtime.get("error"):
        return runtime["error"]
    if not (data.get("mapId") or data.get("desiredMap")):
        return "机载导航尚未加载地图"
    loc = runtime.get("localization") or {}
    if loc.get("error"):
        return loc["error"]
    if loc.get("localized") is False:
        return "正在确定机器人在当前地图中的位置"
    if not data.get("pose"):
        return "等待当前地图中的机器人位姿"
    return "等待机载导航任务服务就绪"


class NavigationSession:
    def __init__(self, conn):
        self.conn = conn
        self.lock = RLock()
        self.changed = Condition(self.lock)
        self.closed = Event()
        self.transfer = None
        self.uploading = None
        self.upload_error = ""
        self.state = {}
        self.retired_epochs = set()
        self.pending = None
        self.inspections = {}
        self.previews = {}
        self.received = None
        self.view_parts = {}
        self.complete_view = None
        self.cloud_request = self.complete_cloud = None
        self.history_request = self.complete_history = None
        self.last_poll = None
        self.unsubscribe = conn.subscribe(USLAM_REPORT, self.receive)

    def inspect(self, query):
        key = uuid.uuid4().hex
        with self.changed:
            if self.closed.is_set() or not self.conn.is_connected:
                raise ValueError("请先连接 AS2")
            self.inspections[key] = None
        try:
            payload = json.dumps(dict(query, id=key))
            self.conn.publish(USLAM_COMMAND, "as2inspect/"+payload)
            with self.changed:
                self.changed.wait_for(lambda: self.inspections[key] or self.closed.is_set(), 4)
                result = self.inspections[key]
                if not result:
                    raise ValueError("机载查询未响应，请检查连接和 as2-inspect 服务")
                if result.get("error"):
                    raise ValueError(result["error"])
                return result
        finally:
            with self.changed:
                self.inspections.pop(key, None)

    def preview(self, map_id, waypoints):
        key = uuid.uuid4().hex
        with self.changed:
            state = self.snapshot()
            if not state.get('pathPreview') or not state.get('available') or state.get('mapId') != map_id:
                raise ValueError('当前地图的机载路径预览不可用')
            scope = dict(epoch=state['epoch'], runtimeId=state.get('runtimeId'), mapId=map_id)
            request = dict(op='status', previewId=key, waypoints=waypoints, **scope)
            frame = self.previews[key] = [None, monotonic(), []]

        def changed():
            return self.closed.is_set() or any(self.state.get(k) != v for k, v in scope.items())

        try:
            self.conn.publish(USLAM_COMMAND, 'as2nav/'+json.dumps(request))
            with self.changed:
                self.changed.wait_for(lambda: frame[0] is not None or changed(), 10)
                if changed() or frame[0] is None:
                    raise ValueError('未收到当前地图的规划结果')
                return frame[0]
        finally:
            with self.changed:
                self.previews.pop(key, None)

    def view_cursor(self):
        return ":".join(frame[0] for frame in (self.complete_view, self.complete_cloud) if frame)

    def wait_view(self, after):
        # All tabs share a single credit. Leave the ROS status clock independent.
        request = None
        with self.lock:
            now = monotonic()
            if self.closed.is_set() or not self.conn.is_connected or self.view_cursor() != after:
                return
            if self.state.get("cloudPull") == "delta16cm" and now-self.received < 2:
                if self.cloud_request is None or now-self.cloud_request[1] >= .5:
                    key = uuid.uuid4().hex
                    self.cloud_request = key, now, []
                    request = dict(op="status", cloudId=key, epoch=self.state["epoch"],
                                   mapId=self.state.get("mapId"))
                timeout = max(0, .5-(now-self.cloud_request[1]))
            else:
                timeout = .5 if self.last_poll is None else max(0, .5-(now-self.last_poll))
        if request:
            self.conn.publish(USLAM_COMMAND, "as2nav/"+json.dumps(request))
        # Wait only in the HTTP worker, never under the live control lock.
        with self.changed:
            self.changed.wait_for(lambda: self.closed.is_set() or self.view_cursor() != after,
                                  timeout=timeout)

    def accumulated(self, snapshot_id):
        """Pull on demand, sharing a single history transfer across browser tabs."""
        request = None
        with self.changed:
            view = self.state.get('localView') or {}
            session = view.get('odomSession')
            if not session or not snapshot_id.startswith(session+':') or not view.get('accumulation'):
                return {}
            if self.complete_history and self.complete_history[0] == snapshot_id:
                _, received, frame = self.complete_history
                return dict(frame, age=frame['age']+monotonic()-received)
            now = monotonic()
            if self.history_request is None or now-self.history_request[-2] >= HISTORY_TRANSFER_SECONDS:
                key = uuid.uuid4().hex
                self.history_request = key, view['accumulation'], session, now, []
                request = dict(op='status', historyId=key, odomSession=session, epoch=self.state['epoch'])
            ticket = self.history_request
        if request:
            self.conn.publish(USLAM_COMMAND, 'as2nav/'+json.dumps(request))
        with self.changed:
            if not self.changed.wait_for(lambda: self.closed.is_set() or self.history_request is not ticket,
                                         timeout=max(0, ticket[-2]+HISTORY_TRANSFER_SECONDS-monotonic())):
                raise TimeoutError('累计点云传输超时')
            if self.complete_history and self.complete_history[0] == ticket[1]:
                return self.complete_history[2]
            return {}

    def receive_view(self, text):
        try:
            _, key, index, total, part = text.split(" ", 4)
            index, total = int(index), int(total)
            if not (0 <= index < total <= 1024 and 0 < len(part) <= 12000):
                return
            with self.lock:
                cloud = self.cloud_request and self.cloud_request[0] == key
                history = self.history_request and self.history_request[0] == key
                preview = self.previews.get(key)
                frame = preview or (self.history_request if history else self.cloud_request if cloud else self.view_parts.get(key))
                if not frame:
                    return
                stamp, parts = frame[-2:]
                if not parts:
                    parts.extend([None]*total)
                if len(parts) != total or (not preview and monotonic()-stamp >= (HISTORY_TRANSFER_SECONDS if history else 2)):
                    self.view_parts.pop(key, None)
                    return
                parts[index] = part
                if None in parts:
                    return
                encoded = "".join(parts)
            decoder = zlib.decompressobj()
            raw = decoder.decompress(base64.b64decode(encoded, validate=True), 64*1024*1024)
            if not decoder.eof or decoder.unused_data:
                return
            if preview:
                result = json.loads(raw)
                with self.changed:
                    preview[0] = result
                    self.changed.notify_all()
                return
            if history:
                if len(raw) < 38 or (len(raw)-32) % 6:
                    return
                age, *origin = struct.unpack_from('<4d', raw)
                if not all(map(math.isfinite, [age, *origin])) or age < 0:
                    return
                result = dict(age=age, origin=origin, session=frame[2],
                              data=base64.b64encode(raw[32:]).decode('ascii'))
                with self.changed:
                    if self.history_request is frame:
                        self.complete_history = frame[1], stamp, result
                        self.history_request = None
                        self.changed.notify_all()
                return
            if cloud:
                if len(raw) < 8 or (len(raw)-2) % 6:
                    return
                age = int.from_bytes(raw[:2], "little")/1000
                if age >= 2:
                    return
                layer = dict(age=age, format="delta16cm", data=base64.b64encode(raw[2:]).decode("ascii"))
                with self.changed:
                    if self.cloud_request is frame and monotonic()-stamp < 2:
                        self.complete_cloud = key, stamp, layer
                        self.cloud_request = None
                        self.changed.notify_all()
                return
            layers = json.loads(raw)
            if not isinstance(layers, dict) or layers.keys() - {"occupied","inflated","attempts"}:
                return
            for name, value in layers.items():
                items = value if name == "attempts" else [value]
                if not isinstance(items, list) or not all(isinstance(x, dict) and
                        isinstance(x.get("age"), (float, int)) and 0 <= x["age"] <= 2 for x in items):
                    return
            with self.changed:
                # A newer completed frame or a map/task change invalidates this one.
                if self.view_parts.get(key) is not frame or monotonic()-stamp >= 2:
                    return
                for earlier in list(self.view_parts):
                    del self.view_parts[earlier]
                    if earlier == key:
                        break
                self.complete_view = key, stamp, layers
                self.changed.notify_all()
        except (ValueError, TypeError, KeyError, zlib.error):
            return

    def receive(self, message):
        text = message.get("data")
        if isinstance(text, dict):
            text = text.get("data")
        if isinstance(text, str) and text.startswith("AS2INSPECT "):
            try:
                report = json.loads(text[11:])
                with self.changed:
                    if isinstance(report, dict) and report.get("id") in self.inspections:
                        self.inspections[report["id"]] = report
                        self.changed.notify_all()
            except (ValueError, TypeError):
                pass
            return
        if isinstance(text, str) and text.startswith("AS2VIEW "):
            self.receive_view(text)
            return
        if not isinstance(text, str) or not text.startswith("AS2NAV "):
            return
        try:
            data = json.loads(text[7:])
        except (ValueError, TypeError):
            return
        if not isinstance(data, dict) or not isinstance(data.get("epoch"), str):
            return
        with self.lock:
            if data["epoch"] in self.retired_epochs:
                return
            changed = data["epoch"] != self.state.get("epoch")
            if changed and self.state.get("epoch"):
                self.retired_epochs.add(self.state["epoch"])
                self.upload_error = ""
            if changed or data.get("ack") == self.pending:
                self.pending = None
            now = monotonic()
            scope = ("epoch", "runtimeId", "mapId", "frame", "phase", "ack", "cloudPull")
            view = data.get('localView')
            if (changed or data.get("runtimeId") != self.state.get("runtimeId") or
                    not isinstance(view, dict) or not view.get('accumulation') or
                    view.get('odomSession') != (self.state.get('localView') or {}).get('odomSession')):
                self.history_request = self.complete_history = None
            if (not isinstance(data.get("localView"), dict) or
                    any(data.get(k) != self.state.get(k) for k in scope)):
                self.view_parts.clear()
                self.complete_view = self.cloud_request = self.complete_cloud = None
            self.view_parts = {k:v for k,v in self.view_parts.items() if now-v[0] < 2}
            key = data.get("viewId")
            if isinstance(key, str) and isinstance(data.get("localView"), dict):
                self.view_parts[key] = now, []
            self.state = data
            self.received = now
            self.changed.notify_all()

    def snapshot(self):
        with self.lock:
            data = dict(self.state)
            if data.get("viewId"):
                data["completeViewId"] = self.view_cursor()
            if self.complete_view:
                key, stamp, layers = self.complete_view
                # The UI adds status age. Carry only the extra age of the older frame.
                offset = self.received-stamp
                def aged(item):
                    if isinstance(item, list):
                        return [aged(x) for x in item]
                    return dict(item, age=item["age"]+offset)
                if monotonic()-stamp < 2:
                    data["localView"] = {**data["localView"], **{k:aged(v) for k,v in layers.items()}}
            if self.complete_cloud:
                _, stamp, layer = self.complete_cloud
                # Charge the whole request round trip to the sample, conservatively.
                sample_age = layer["age"] + (monotonic()-stamp)
                if sample_age < 2 and monotonic()-self.received < 2:
                    data["localView"] = dict(data["localView"], cloud=dict(layer, ageAtRead=sample_age))
            if self.pending:
                data["pending"] = self.pending
            age = None if self.received is None else monotonic()-self.received
        if self.uploading:
            data.update(available=False, phase="uploading", candidateMapId=self.uploading)
        if self.upload_error and not data.get("desiredMap"):
            data.update(available=False, phase="error", error=self.upload_error)
        data.update(connected=bool(self.conn.is_connected), age=age)
        data["note"] = navigation_note(data)
        if self.upload_error and data.get("desiredMap"):
            data["uploadError"] = self.upload_error
        if not self.conn.is_connected:
            data.update(available=False, phase="offline", note="请先连接 AS2")
        elif not data.get("epoch"):
            data.update(available=False, phase="offline", note="等待机载导航服务响应")
        elif age is not None and age >= 2:
            # The live layers and pose share the same report clock. Keep the
            # last task identity and phase so pause and stop stay accessible.
            data.update(available=False, stale=True, pose=None, path=[],
                        note=f"已 {age:.0f} 秒未收到机载导航状态，等待更新")
        if data.get("stale") or data.get("phase") == "offline":
            data.pop("localView", None)
            data.pop("drive", None)
            if data.get("runtime"):
                data["runtime"] = dict(data["runtime"], localization=None)
        # Keep old map geometry out of offline, loading and unlocalized views.
        if (not data.get("mapId") or data.get("frame") != "map" or
                data.get("phase") in ("offline", "uploading", "loading", "localizing", "error")):
            data.update(pose=None, path=[])
        elif data.get("phase") != "running":
            data.update(path=[])
        return data

    def action(self, command, *, follow=False):
        op = command["op"]
        if op not in ("status", "load_map"):
            key = self._publish(command)
            return dict(self.snapshot(), pending=key)
        if not self.conn.is_connected:
            raise ValueError("请先连接 AS2")
        if op == "load_map":
            return self.load_map(command.get("mapId"))
        with self.lock:
            now = monotonic()
            publish = not follow or self.last_poll is None or now-self.last_poll >= .5
            if self.state.get("cloudPull") == "delta16cm":
                # The onboard timer already sends the full navigation report.
                if follow and now-self.received < 2:
                    publish = False
            if publish:
                self.last_poll = now
        if publish:
            self.conn.publish(USLAM_COMMAND, "as2nav/"+json.dumps(command))
        return self.snapshot()

    def _publish(self, command, expected_epoch=None):
        """Return the request ID even when the peer acknowledges synchronously."""
        if not self.conn.is_connected:
            raise ValueError("请先连接 AS2")
        with self.lock:
            epoch = self.state.get("epoch")
            if expected_epoch is not None and epoch != expected_epoch:
                raise ValueError("机载导航服务已重启，地图传输已取消")
            if command["op"] in MOTION_COMMANDS and (
                    self.uploading or (self.upload_error and not self.state.get("desiredMap"))):
                raise ValueError(self.upload_error or "地图仍在传输，请等待定位完成")
            if not epoch:
                raise ValueError("机载导航服务尚未响应")
            key = uuid.uuid4().hex
            payload = "as2nav/"+json.dumps(dict(command, epoch=epoch, id=key), allow_nan=False)
            # Capture the bridge epoch and pending request as one operation.
            if command["op"] in USER_COMMANDS:
                self.pending = key
        try:
            self.conn.publish(USLAM_COMMAND, payload)
        except Exception:
            with self.lock:
                if self.pending == key:
                    self.pending = None
            raise
        return key

    def load_map(self, key):
        bundle = map_bundle(key)
        with self.lock:
            if not self.state.get("epoch"):
                raise ValueError("等待机载导航服务响应")
            if self.transfer and self.transfer.is_alive():
                raise ValueError("正在传输地图，请等待完成")
            self.uploading, self.upload_error = key, ""
            self.transfer = Thread(target=self.upload, args=(key, bundle, self.state["epoch"]), daemon=True)
            self.transfer.start()
        return self.snapshot()

    def exchange(self, command, epoch):
        key = self._publish(command, epoch)
        deadline = monotonic()+15
        with self.changed:
            while not self.closed.is_set():
                if self.state.get("epoch") != epoch:
                    raise ValueError("机载导航服务已重启，地图传输已取消")
                if self.state.get("ack") == key:
                    if self.state.get("error"):
                        raise ValueError(self.state["error"])
                    return dict(self.state)
                if not self.conn.is_connected:
                    raise ValueError("地图传输连接已断开")
                remaining = deadline-monotonic()
                if remaining <= 0:
                    raise ValueError("地图传输等待机载确认超时")
                self.changed.wait(remaining)
            raise ValueError("地图传输已关闭")

    def upload(self, key, bundle, epoch):
        try:
            digest = hashlib.sha256(bundle).hexdigest()
            reply = self.exchange(dict(op="map_begin", mapId=key, size=len(bundle), sha=digest, reuse=True), epoch)
            upload = reply.get("upload") or {}
            start = upload.get("nextOffset", 0)
            if start and (upload.get("mapId") != key or upload.get("sha") != digest or
                          upload.get("size") != len(bundle) or type(start) is not int or not 0 < start <= len(bundle)):
                raise ValueError("机载地图接收偏移不一致")
            for offset in range(start, len(bundle), MAP_CHUNK_BYTES):
                chunk = bundle[offset:offset+MAP_CHUNK_BYTES]
                reply = self.exchange(dict(op="map_chunk", mapId=key, offset=offset,
                    data=base64.b64encode(chunk).decode()), epoch)
                if reply.get("upload", {}).get("nextOffset") != offset + len(chunk):
                    raise ValueError("机载地图接收偏移不一致")
            self.exchange(dict(op="map_commit", mapId=key), epoch)
        except (ValueError, OSError, TypeError, KeyError) as exc:
            with self.lock:
                if self.state.get("epoch") == epoch:
                    self.upload_error = str(exc)
        finally:
            self.uploading = None

    def close(self):
        self.closed.set()
        with self.changed:
            self.changed.notify_all()
        self.unsubscribe()


def map_bundle(key):
    """Resolve only the server catalog. Browser pixels and paths are never trusted."""
    import re
    from data.library.resource_store import find
    from mapping.grid import grid_io
    if not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{32}", key):
        raise ValueError("请选择已保存的真实导航栅格")
    folder = find("maps", key)
    if any((folder/name).is_symlink() for name in ("info.json", "poses.json", "grid.json", "registration.json")):
        raise ValueError("地图文件无效")
    info = json.loads((folder/"info.json").read_bytes())
    if str(info.get("source", "")).startswith("sim-") or info.get("simulation"):
        raise ValueError("仿真地图不能加载到真机")
    grid = grid_io.read_map(folder, preview=True)
    data = dict(width=grid["width"], height=grid["height"], resolution=grid["resolution"],
                origin=[*grid["origin"], grid.get("yaw", 0)],
                pixels=base64.b64encode(bytes(grid["pixels"])).decode())
    from mapping.registration.local_map import cloud_file, verified_geometry
    metadata = dict(info=info)
    if info.get("pcd"):
        # camera_init is not the grid frame. Send the verified projection.
        raw, poses, registration = verified_geometry(folder, info, grid["version"])
        name = "map.pcd"
        metadata.update(poses=json.loads(poses), registration=json.loads(registration))
    else:
        path = cloud_file(folder)
        if path is None or path.suffix.lower() != ".pcd":
            raise ValueError("地图缺少关联的原始三维 PCD，无法启动点云定位，请重新保存完整地图")
        raw, name = path.read_bytes(), path.name
    cloud = dict(format="pcd", name=name, sha256=hashlib.sha256(raw).hexdigest(),
                 data=base64.b64encode(raw).decode())
    for filename in ("poses.json", "grid.json", "registration.json"):
        if filename.removesuffix(".json") in metadata:
            continue
        path = folder/filename
        if path.is_file() and not path.is_symlink():
            metadata[filename.removesuffix(".json")] = json.loads(path.read_bytes())
    return json.dumps(dict(mapId=key, grid=data, cloud=cloud, metadata=metadata),
                      separators=(",", ":"), allow_nan=False).encode()
