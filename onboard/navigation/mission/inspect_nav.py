"""Read-only, bounded navigation diagnostics on the private ROS domain."""
import json
import os
from pathlib import Path
import re
import shutil
import stat
import time

ROOT = Path.home() / 'as2_platform/maps/nav'
LOGS = ('nav_localization', 'nav_driver', 'controller_server', 'planner_server',
        'collision_monitor', 'velocity_smoother', 'bt_navigator', 'nav_sensors',
        'nav_factory', 'nav_perception', 'scan_planner_node', 'closed_loop_controller',
        'nav_accumulated', 'as2_ekf', 'sensor_clock',
        'fastlio_mapping', 'nav_reference', 'map_server', 'behavior_server', 'lifecycle_manager')
KEY = re.compile('[0-9a-f]{32}')


def read_file(path, limit, tail=False):
    if path.is_symlink():
        raise ValueError()
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    fd = os.open(path, flags | getattr(os, 'O_BINARY', 0))
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError()
        if tail:
            stream.seek(max(0, info.st_size - limit))
        return stream.read(limit), int(info.st_mtime)


def inspect_nav(root, query):
    if root.is_symlink():
        raise ValueError()
    if query['op'] == 'overview':
        page = query.get('page', 0)
        if type(page) is not int or not 0 <= page <= 10000:
            raise ValueError()
        folders = sorted(p for p in root.iterdir() if KEY.fullmatch(p.name)
                         and not p.is_symlink() and p.is_dir())
        maps = []
        for folder in folders[page*8:page*8+8]:
            try:
                info = json.loads(read_file(folder/'metadata.json', 2*1024*1024)[0])['info']
                name = str(info['name'])[:48]
            except (OSError, ValueError, KeyError, TypeError):
                name = ''
            files = [folder/f for f in ('map.pgm', 'map.yaml', 'map.pcd', 'metadata.json')]
            sizes = [f.stat().st_size if not f.is_symlink() and f.is_file() else 0 for f in files]
            logs = []
            for source in LOGS:
                try:
                    info = (folder/(source+'.log')).lstat()
                except OSError:
                    continue
                if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                    logs.append(source)
            maps.append(dict(id=folder.name, name=name, bytes=sum(sizes), logs=logs,
                             missing=[f.name for f, size in zip(files, sizes) if not size]))
        mem = dict(line.split(':', 1) for line in Path('/proc/meminfo').read_text().splitlines())
        return dict(clock=int(time.time()), maps=maps, total=len(folders), logs=LOGS, free=shutil.disk_usage(root).free,
                    load=round(os.getloadavg()[0], 2), memory=int(mem['MemAvailable'].split()[0])*1024,
                    uptime=int(float(Path('/proc/uptime').read_text().split()[0])))
    if query['op'] != 'log' or query.get('source') not in LOGS or not KEY.fullmatch(query['mapId']):
        raise ValueError()
    folder = root/query['mapId']
    if folder.is_symlink():
        raise ValueError()
    raw, modified = read_file(folder/(query['source']+'.log'), 8192, True)
    text = re.sub(r'\x1b\[[0-9;]*m', '', raw.decode('utf8', 'replace'))
    lines = [line[:250] for line in text.splitlines()[-12:]
             if not re.search(r'(?i)password|token|secret|authorization|aes.key|private.key', line)]
    return dict(text='\n'.join(lines)[-1200:], modified=modified)


def main():
    import rclpy
    from rclpy.qos import qos_profile_sensor_data
    from std_msgs.msg import String
    rclpy.init()
    node = rclpy.create_node('as2_inspect_nav')
    publisher = node.create_publisher(String, '/uslam/server_log', 5)
    window, count = 0, 0

    def receive(msg):
        nonlocal window, count
        text = msg.data
        now = time.monotonic()
        if now - window >= 1:
            window, count = now, 0
        if len(text) > 512 or count >= 10:
            return
        try:
            if text.startswith('"'):
                text = json.loads(text)
            if not text.startswith('as2inspect/'):
                return
            query = json.loads(text[11:])
            key = query['id']
            if not KEY.fullmatch(key):
                return
        except (ValueError, KeyError, TypeError):
            return
        count += 1
        try:
            result = inspect_nav(ROOT, query)
        except (ValueError, KeyError, OSError, TypeError):
            result = dict(error='无法读取指定地图或日志')
        payload = json.dumps(dict(id=key, **result), ensure_ascii=False)
        publisher.publish(String(data='AS2INSPECT '+payload))

    node.create_subscription(String, '/uslam/client_command', receive, qos_profile_sensor_data)
    try:
        rclpy.spin(node)
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
