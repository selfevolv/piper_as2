"""Persistent Nav2 guidance from measured map-frame survey tracks only."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import tempfile

_pool = ThreadPoolExecutor(max_workers=1)
_jobs = {}


def build(sessions, revision):
    """Simplify each pass separately. Revisit links are candidates for local replanning."""
    import numpy as np

    tracks = [np.asarray(row, dtype=float) for row in sessions if len(row) > 1]
    if not tracks:
        raise ValueError("没有可用建图轨迹")
    points = np.concatenate(tracks)
    if points.shape != (len(points), 2) or not np.isfinite(points).all():
        raise ValueError("无效建图轨迹")

    # Use an indexed neighbourhood instead of an N by N distance matrix.
    cells = defaultdict(list)
    candidates = []
    spans = []
    start = 0
    for track in tracks:
        spans.append((start, start+len(track)-1))
        distance = 0.
        for j, (x, y) in enumerate(track, start):
            if j > start:
                distance += math.dist(points[j-1], points[j])
            u, v = math.floor(x/.05), math.floor(y/.05)
            for a in range(u-1, u+2):
                for b in range(v-1, v+2):
                    for i, previous in cells.get((a, b), ()):
                        if i < start or distance-previous > 1.:
                            gap = math.dist(points[i], points[j])
                            if gap <= .05:
                                candidates.append((gap, i, j))
            cells[u, v].append((j, distance))
        start += len(track)
    links = []
    for _, i, j in sorted(candidates):
        if all(math.dist(points[i], points[u]) > .35 for u, _ in links):
            links.append((i, j))

    anchors = {idx for edge in links for idx in edge}
    edges = []
    for first, last in spans:
        fixed = sorted({first, last} | {i for i in anchors if first <= i <= last})
        pending = list(zip(fixed, fixed[1:]))
        while pending:
            i, j = pending.pop()
            delta = points[j]-points[i]
            offsets = points[i:j+1]-points[i]
            scale = np.clip((offsets@delta)/max(delta@delta, 1e-15), 0, 1)
            error = np.linalg.norm(offsets-scale[:, None]*delta, axis=1)
            k = int(error.argmax())
            if error[k] > .05:
                pending.extend(((i, i+k), (i+k, j)))
            elif math.dist(points[i], points[j]) > 0:
                edges.append((i, j))
    if not edges:
        raise ValueError("轨迹没有位移")
    edges = sorted(set(edges+links))
    ids = {n: i+1 for i, n in enumerate(sorted({v for edge in edges for v in edge}))}
    if len(ids)+2*len(edges) > 65535:
        raise ValueError("路网超过 Nav2 可用编号范围")
    features = [dict(type="Feature", properties=dict(id=i, frame="map"),
                     geometry=dict(type="Point", coordinates=points[n].tolist())) for n, i in ids.items()]
    for a, b in edges:
        for i, j in ((a, b), (b, a)):
            props = dict(id=len(features)+1, startid=ids[i], endid=ids[j], revisit=(a,b) in links)
            geometry = dict(type="MultiLineString", coordinates=[points[[i,j]].tolist()])
            features.append(dict(type="Feature", properties=props, geometry=geometry))
    return dict(type="FeatureCollection", features=features, map=revision, nodes=len(ids),
                roads=len(edges), revisits=len(links), source="survey")


def read(item):
    path = item.folder / "network.geojson"
    if not path.is_file() or path.is_symlink():
        return None
    graph = json.loads(path.read_bytes())
    if graph.get("map") == item.survey["id"] and graph.get("source") == "survey":
        return graph


def status(item):
    task = _jobs.get(item.folder)
    graph = read(item)
    result = dict(ready=bool(graph), pending=bool(task and not task.done()),
                  available=(item.folder/"trace.json").is_file())
    if task and task.done() and task.exception():
        result["error"] = "请检查建图轨迹是否完整且有实际位移"
    if graph:
        result.update({k: graph[k] for k in ("nodes", "roads", "revisits")})
    return result


def generate(item, force=False):
    state = status(item)
    if state["pending"] or not state["available"] or (state["ready"] and not force):
        return
    _jobs[item.folder] = _pool.submit(_build, item.folder, item.survey["id"])


def _build(folder, revision):
    path = folder/"trace.json"
    if path.is_symlink():
        raise ValueError("无效建图轨迹")
    trace = json.loads(path.read_bytes())
    if trace["map"] != revision or trace["frame"] != "map":
        raise ValueError("建图轨迹与地图不匹配")
    save(folder/"network.geojson", build(trace["sessions"], revision))


def save(path, graph):
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        tmp = Path(temp)/path.name
        tmp.write_text(json.dumps(graph, allow_nan=False))
        tmp.replace(path)


def select(work, graph):
    path = work/"active-network.geojson"
    if graph is None:
        path.unlink(missing_ok=True)
    else:
        save(path, graph)
