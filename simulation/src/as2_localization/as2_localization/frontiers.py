"""Explore Lite candidates. Motion always belongs to the existing Mission."""
import ctypes as ct
import math
from pathlib import Path

import numpy as np

from shared.as2 import RADIUS, STOP_RADIUS

PLUGIN = Path(__file__).resolve().parents[4]/".cache/ros-lab/lyrical/frontiers.so"


def goals(grid, position):
    info = grid.info
    p = info.origin.position
    x,y = position[:2]
    res = info.resolution
    cells = np.ascontiguousarray(grid.data, np.int8).reshape(info.height, info.width)
    out = np.empty((64,3), np.float64)
    search = ct.CDLL(str(PLUGIN)).search
    search.argtypes = [ct.c_uint,ct.c_uint,ct.c_double,ct.c_double,ct.c_double,ct.c_void_p,
                       ct.c_double,ct.c_double,ct.c_double,ct.c_void_p,ct.c_int]
    search.restype = ct.c_int
    n = search(info.width, info.height, res, p.x, p.y, cells.ctypes.data,
               x,y,2*RADIUS,out.ctypes.data,len(out))
    if n < 0:
        raise ValueError("Explore Lite search failed")
    # The frontier itself is unknown. Approach from a footprint in known free space.
    # Approach must clear Collision Monitor's stop zone, including the cell
    # diagonal between the continuous goal and a rasterized obstacle.
    k = math.ceil(STOP_RADIUS/res + math.sqrt(2))
    yy,xx = np.ogrid[-k:k+1,-k:k+1]
    disk = xx*xx+yy*yy <= k*k
    targets = []
    for fx,fy,length in out[:n]:
        a = math.atan2(fy-y,fx-x)
        for offset in np.arange(k*res, 2., res):
            gx,gy = fx-offset*math.cos(a), fy-offset*math.sin(a)
            if math.hypot(gx-x,gy-y) < 2*RADIUS:
                break
            i,j = math.floor((gx-p.x)/res),math.floor((gy-p.y)/res)
            if not (k <= i < info.width-k and k <= j < info.height-k):
                continue
            if np.all(cells[j-k:j+k+1,i-k:i+k+1][disk] == 0):
                targets.append([float(gx),float(gy),float(a)])
                break
    return targets


def visible_goal(grid, pose):
    """The survey driver follows straight segments. Use reachable Explore Lite frontiers."""
    info = grid.info
    origin = info.origin.position
    res = info.resolution
    cells = np.asarray(grid.data, dtype=np.int8).reshape(info.height, info.width)
    k = math.ceil(RADIUS/res)
    dy, dx = np.mgrid[-k:k+1, -k:k+1]
    disk = dx*dx+dy*dy <= k*k
    for x, y, _ in goals(grid, pose):
        n = math.ceil(math.dist(pose[:2], (x,y))/res)+1
        line = np.linspace(pose[:2], (x,y), n)
        i, j = np.floor((line-[origin.x,origin.y])/res).astype(int).T
        if (i.min() >= k and i.max()+k < info.width and j.min() >= k and j.max()+k < info.height
                and not cells[j[:,None]+dy[disk], i[:,None]+dx[disk]].any()):
            return [(x,y)]
    return []


class Explorer:
    """One bounded search at a time. Mission owns all goal handles and user consent."""
    def __init__(self):
        from concurrent.futures import ThreadPoolExecutor
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.search = self.suspended = None
        self.candidates = []
        self.visited = []
        self.active = False

    def close(self):
        self.pool.shutdown(cancel_futures=True)

    def request(self, node):
        if (not node.has_localization() or node.phase not in ("ready", "arrived", "paused")
                or not node.stationary() or self.active
                or node.follow or (node.done and not node.done.done())):
            node.note = "探索需要定位有效、停车且无执行中的任务"
            return
        if node.phase == "paused" and node.goal:
            if not node.waypoints:
                node.note = "请先结束单点任务"
                return
            self.suspended = (node.waypoints, node.auto_yaw, node.completed,
                              node.loop_number, node.loops, node.goal)
        node.clear_task()
        node.stop("ready")
        self.active = True
        self.search = self.pool.submit(goals, node.grid, node.position())

    def cancel(self):
        if self.search:
            self.search.cancel()
        self.search = None
        self.candidates = []
        self.suspended = None
        self.active = False

    def restore(self, node):
        saved = self.suspended
        self.cancel()
        if saved:
            node.clear_task()
            (node.waypoints,node.auto_yaw,node.completed,
             node.loop_number,node.loops,node.goal) = saved
            node.stop("paused", "巡检已恢复，请确认后重新规划")

    def tick(self, node):
        if not node.has_localization():
            if self.active:
                self.restore(node)
            return
        if not self.active:
            return
        if self.search:
            if not self.search.done():
                return
            try:
                self.candidates = [p for p in self.search.result()
                    if all(math.dist(p[:2],v[:2]) > RADIUS for v in self.visited)]
            except (ValueError, OSError) as exc:
                self.restore(node)
                node.note = str(exc)
                return
            self.search = None
        if node.phase == "arrived":
            self.visited.append(node.goal)
            self.restore(node)
        elif node.phase == "ready" or (node.phase == "blocked" and node.evaluation is None):
            if not self.candidates:
                self.restore(node)
                node.note = "没有可安全到达的新边界"
                return
            node.clear_task()
            node.request_plan(self.candidates.pop(0))
        elif node.phase == "blocked":
            self.restore(node)
