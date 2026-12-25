"""Transactional map transfer and lifecycle adapter for the onboard Nav2 launch.

The web catalog's grid is bottom-up. Nav2 receives a standard top-down PGM and
map_server YAML. Runtime readiness belongs to the injected localization launch,
not to the transfer acknowledgment or the process merely being alive.
"""

import base64
import binascii
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil


MAP_ID = re.compile(r'(?:[0-9a-f]{32}|(?:pcd-)?[0-9a-f]{64})\Z')
SHA = re.compile(r'[0-9a-f]{64}\Z')


def identity(value):
    if not isinstance(value, str) or not MAP_ID.fullmatch(value):
        raise ValueError('无效的导航地图标识')
    return value


def decode_grid(document, map_id):
    if not isinstance(document, dict) or document.get('mapId') != map_id:
        raise ValueError('地图内容与请求标识不一致')
    grid = document.get('grid')
    if not isinstance(grid, dict):
        raise ValueError('缺少导航栅格')
    width, height = grid.get('width'), grid.get('height')
    if type(width) is not int or type(height) is not int or min(width, height) <= 0:
        raise ValueError('无效的地图尺寸')
    resolution, origin = grid.get('resolution'), grid.get('origin')
    if type(resolution) not in (int, float) or not math.isfinite(resolution) or resolution <= 0:
        raise ValueError('无效的地图分辨率')
    if (
        not isinstance(origin, list)
        or len(origin) != 3
        or any(type(x) not in (int, float) or not math.isfinite(x) for x in origin)
    ):
        raise ValueError('无效的地图原点')
    try:
        pixels = base64.b64decode(grid['pixels'], validate=True)
    except (KeyError, TypeError, ValueError, binascii.Error) as exc:
        raise ValueError('栅格像素编码无效') from exc
    if len(pixels) != width * height:
        raise ValueError('栅格像素数与尺寸不一致')
    header = f'P5\n{width} {height}\n255\n'.encode('ascii')
    top_down = b''.join(pixels[y * width : (y + 1) * width] for y in range(height - 1, -1, -1))
    # map_server trinary defaults preserve unknown gray 205. Resolution and
    # origin are copied unchanged from the catalog. No geometry comes from TF.
    metadata = dict(
        image='map.pgm',
        mode='trinary',
        resolution=resolution,
        origin=origin,
        negate=0,
        occupied_thresh=0.65,
        free_thresh=0.196,
    )
    return header + top_down, metadata


def map_files(folder, map_id, digest):
    """Derive the exact files consumed by ROS from a verified immutable bundle."""
    bundle = (folder / 'bundle.json').read_bytes()
    if hashlib.sha256(bundle).hexdigest() != digest:
        raise ValueError('地图传输摘要不一致')
    try:
        document = json.loads(bundle)
    except (ValueError, UnicodeError) as exc:
        raise ValueError('导航地图内容不是有效 JSON') from exc
    pgm, metadata = decode_grid(document, map_id)
    files = {'map.pgm': pgm}
    cloud = document.get('cloud')
    if cloud is not None:
        if not isinstance(cloud, dict) or cloud.get('format') != 'pcd':
            raise ValueError('必须提供原始 PCD 定位地图')
        try:
            raw = base64.b64decode(cloud['data'], validate=True)
        except (KeyError, ValueError, binascii.Error) as exc:
            raise ValueError('定位地图编码无效') from exc
        if hashlib.sha256(raw).hexdigest() != cloud.get('sha256'):
            raise ValueError('定位地图摘要不一致')
        files['map.pcd'] = raw
    files['metadata.json'] = json.dumps(document.get('metadata', {}), allow_nan=False).encode()
    # JSON is a valid YAML subset, understood by the official map_server.
    files['map.yaml'] = json.dumps(metadata, allow_nan=False).encode()
    files['manifest.json'] = json.dumps(dict(mapId=map_id, sha=digest)).encode()
    return files


def verify_files(folder, files):
    if folder.is_symlink():
        raise ValueError('机载地图目录无效')
    for name, expected in files.items():
        path = folder / name
        if path.is_symlink() or path.read_bytes() != expected:
            raise ValueError('机载地图文件与原始数据不一致：' + name)


def sync_directory(path):
    if os.name == 'posix':
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def install_map(upload):
    """Validate in staging. Publish the complete directory without touching the live stack."""
    if upload['nextOffset'] != upload['size']:
        raise ValueError('地图传输尚未完成')
    folder = upload['folder']
    files = map_files(folder, upload['mapId'], upload['sha'])
    target = folder.parent / upload['mapId']
    if target.exists():
        if (target / 'manifest.json').read_bytes() != files['manifest.json']:
            raise ValueError('同一地图标识已有不同内容，原地图保留')
        verify_files(target, files)
        if hashlib.sha256((target / 'bundle.json').read_bytes()).hexdigest() != upload['sha']:
            raise ValueError('机载地图原始数据已变化')
        shutil.rmtree(folder)
    else:
        # Durable publication on the onboard filesystem, never partial writes
        # into a directory already in use by map_server.
        with (folder / 'bundle.json').open('r+b') as stream:
            os.fsync(stream.fileno())
        for name, payload in files.items():
            with (folder / name).open('wb') as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
        sync_directory(folder)
        folder.rename(target)
        sync_directory(target.parent)


def discard_orphans(root):
    # Only the single bridge owns staging. Do not remove user map folders.
    for folder in root.glob('.upload-*'):
        if re.fullmatch(r'\.upload-[0-9a-f]{16}', folder.name) and folder.is_dir() and not folder.is_symlink():
            shutil.rmtree(folder)


def prepare_upload(root, upload, data):
    """Operate on a copy of the cursor. Only the bridge can publish a new cursor."""
    op = data['op']
    map_id = identity(data['mapId'])
    if op == 'map_begin':
        size, digest = data['size'], data['sha']
        if type(size) is not int or size <= 0 or not isinstance(digest, str) or not SHA.fullmatch(digest):
            raise ValueError('地图传输大小或摘要无效')
        if upload and all(upload[k] == data[k] for k in ('mapId', 'size', 'sha')):
            return upload
        folder = root / ('.upload-' + secrets.token_hex(8))
        folder.mkdir()
        try:
            offset = 0
            saved = root / map_id / 'bundle.json'
            if (data.get('reuse') is True and saved.is_file() and saved.stat().st_size == size
                    and hashlib.sha256(saved.read_bytes()).hexdigest() == digest):
                shutil.copyfile(saved, folder / 'bundle.json')
                offset = size
            else:
                (folder / 'bundle.json').touch()
            return dict(mapId=map_id, size=size, sha=digest, nextOffset=offset, folder=folder)
        except Exception:
            shutil.rmtree(folder)
            raise
    if not upload or map_id != upload['mapId']:
        raise ValueError('地图传输不存在或已变化')
    if op == 'map_commit':
        install_map(upload)
        return None
    if op == 'map_chunk':
        offset = data['offset']
        try:
            raw = base64.b64decode(data['data'], validate=True)
        except (TypeError, ValueError, binascii.Error) as exc:
            raise ValueError('地图数据块编码无效') from exc
        if type(offset) is not int or offset < 0 or not raw or offset + len(raw) > upload['size']:
            raise ValueError('地图数据块范围无效')
        path = upload['folder'] / 'bundle.json'
        if offset < upload['nextOffset']:
            with path.open('rb') as stream:
                stream.seek(offset)
                if offset + len(raw) > upload['nextOffset'] or stream.read(len(raw)) != raw:
                    raise ValueError('重复地图数据块内容不一致')
            return upload
        if offset != upload['nextOffset']:
            raise ValueError('地图数据块不连续')
        with path.open('r+b') as stream:
            stream.seek(offset)
            stream.write(raw)
        upload['nextOffset'] += len(raw)
        return upload
    raise ValueError('不支持的地图操作')


class MapRuntime:
    """The ROS executor owns the intent, transfer cursor and current stack.

    File transfers and stack replacement run off the executor. Only finish()
    commits an upload, and only tick() adopts a launch result.
    """

    def __init__(self, root, launcher, state_dir=None):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.launcher = launcher
        self.intent = Path(state_dir) / 'navigation-map.json' if state_dir else None
        self.desired_map = self.runtime_id = None
        self.runtime = self.upload = None
        self.runtime_status = {}
        self.error = ''
        self._files = ThreadPoolExecutor(1, thread_name_prefix='nav-map')
        self._files.submit(discard_orphans, self.root)
        self._worker = ThreadPoolExecutor(1, thread_name_prefix='nav-stack')
        self._transfer = self._job = None
        self._closed = False
        self._close_error = None

    @property
    def transferring(self):
        return self.upload is not None or self._transfer is not None

    @property
    def runtime_map_id(self):
        return self.desired_map and self.desired_map['id']

    @property
    def active_map_id(self):
        if self.runtime_status.get('phase') == 'ready':
            return self.runtime_map_id
        return None

    def _failed(self, exc):
        self.error = str(exc)
        self.runtime_status = dict(phase='error', error=self.error)

    def _replace(self, previous, generation, target, verified):
        # The single replacement worker owns this latch. Once cleanup fails,
        # no map may publish TF until systemd has reaped the unit.
        if self._close_error:
            raise RuntimeError(self._close_error)
        if previous is not None:
            try:
                previous.close()
            except Exception as exc:
                self._close_error = '旧导航实例未确认退出，请重启机载导航服务：' + str(exc)
                raise RuntimeError(self._close_error) from exc
        if not target or generation != self.runtime_id:
            return None
        folder = self.root / target['id']
        if not verified:
            verify_files(folder, map_files(folder, target['id'], target['version']))
        if generation == self.runtime_id:
            return self.launcher(folder, target['id'])
        return None

    def _schedule(self, verified=False):
        generation = self.runtime_id
        future = self._worker.submit(self._replace, self.runtime, generation, self.desired_map, verified)
        self.runtime = None
        self._job = generation, future

    def _select(self, target, *, verified=False):
        self.runtime_id = secrets.token_hex(16) if target else None
        self.desired_map = target
        self.error = ''
        self.runtime_status = dict(phase='localizing' if target else 'stopping')
        if not self._job:
            self._schedule(verified)

    def tick(self):
        if self._job:
            generation, future = self._job
            if not future.done():
                return self.snapshot()
            self._job = None
            try:
                self.runtime = future.result()
            except Exception as exc:
                if generation == self.runtime_id:
                    self._failed('机载导航切换失败：' + str(exc))
            if generation != self.runtime_id:
                self._schedule()
                return self.snapshot()
            if self.runtime is None and not self.desired_map and not self.error:
                self.runtime_status = {}
        if self.runtime is not None:
            try:
                status = self.runtime.tick()
                if not isinstance(status, dict) or status.get('phase') not in ('localizing', 'ready', 'error', 'recovering'):
                    raise ValueError('机载导航运行状态无效')
                self.runtime_status = status
                self.error = status.get('error', '')
            except Exception as exc:
                self._failed(exc)
        # The connection owns the native processes. After transport loss only
        # a fresh bridge generation can restore the persisted map intent.
        lost = getattr(self.launcher, 'lost', None)
        if isinstance(lost, Exception):
            raise ConnectionError('机载生命周期服务已断开') from lost
        return self.snapshot()

    def snapshot(self):
        upload = None
        if self.upload:
            upload = {key: self.upload[key] for key in ('mapId', 'size', 'sha', 'nextOffset')}
        return dict(
            phase=self.runtime_status.get('phase', 'idle'),
            mapId=self.active_map_id,
            candidateMapId=upload['mapId'] if upload else self.runtime_map_id,
            desiredMap=self.desired_map, runtimeId=self.runtime_id,
            upload=upload, error=self.error, runtime=self.runtime_status,
        )

    def prepare(self, data):
        if self._transfer:
            raise ValueError('正在处理地图传输请求')
        if (data.get('op') == 'map_commit' and not self.upload and self.runtime_map_id
                and data.get('mapId') == self.runtime_map_id):
            # A lost acknowledgment must not relaunch an already committed map.
            self._transfer = self._files.submit(lambda: None)
        else:
            cursor = self.upload.copy() if self.upload else None
            self._transfer = self._files.submit(prepare_upload, self.root, cursor, dict(data))
        return self._transfer

    def finish(self, future):
        if future is not self._transfer:
            raise ValueError('该地图传输已取消')
        self._transfer = None
        try:
            result = future.result()
            previous = self.upload
            self.upload = result
            if result is None and previous:
                target = dict(id=previous['mapId'], version=previous['sha'])
                if self.intent:
                    self.intent.parent.mkdir(parents=True, exist_ok=True)
                    temp = self.intent.with_suffix('.tmp')
                    temp.write_text(json.dumps(dict(schema=1, desiredMap=target)), encoding='utf8')
                    temp.replace(self.intent)
                self._select(target, verified=True)
            elif result and previous and result['folder'] != previous['folder']:
                self._files.submit(shutil.rmtree, previous['folder'])
        except (ValueError, TypeError, KeyError, OSError) as exc:
            if self.upload and self.upload['size'] == self.upload['nextOffset']:
                # A completed but corrupt candidate cannot be resumed.
                self.cancel_upload()
            raise ValueError(str(exc)) from exc
        return self.snapshot()

    def command(self, data):
        return self.finish(self.prepare(data))

    def restore(self):
        if not self.intent or not self.intent.exists():
            return
        try:
            record = json.loads(self.intent.read_bytes())
            target = record['desiredMap']
            if record['schema'] != 1 or not SHA.fullmatch(target['version']):
                raise ValueError('无效的地图版本')
            self._select(dict(id=identity(target['id']), version=target['version']))
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self._failed('无法恢复地图记录：' + str(exc))

    def reload(self):
        if self.transferring:
            raise ValueError('请等待地图传输完成')
        if self.desired_map:
            self._select(self.desired_map)

    def retry(self):
        if not self.desired_map:
            raise ValueError('请先加载地图')
        if not self._job:
            self.reload()

    def cancel_upload(self):
        cursor, pending = self.upload, self._transfer
        self.upload = self._transfer = None
        if not cursor and not pending:
            return

        def cleanup():
            folders = {cursor['folder']} if cursor else set()
            if pending and not pending.cancelled() and not pending.exception():
                result = pending.result()
                if result:
                    folders.add(result['folder'])
            for folder in folders:
                if folder.exists():
                    shutil.rmtree(folder)
        self._files.submit(cleanup)

    def unload(self):
        self.cancel_upload()
        if self.intent:
            self.intent.unlink(missing_ok=True)
        self._select(None)

    def close(self, preserve=False):
        if self._closed:
            return
        self._closed = True
        try:
            if not preserve and self.intent:
                self.intent.unlink(missing_ok=True)
        finally:
            self.cancel_upload()
            self._select(None)
            self._files.shutdown()
            self._worker.shutdown()
            if self._job:
                _, future = self._job
                self._job = None
                if not future.exception():
                    stack = future.result()
                    if stack is not None:
                        stack.close()
