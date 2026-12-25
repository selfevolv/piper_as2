"""Export a connected RTAB-Map database as a separate unapproved candidate."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile

import numpy as np
from nav_msgs.msg import OccupancyGrid

from shared.as2 import HEIGHT
from as2_localization.experiment import save_map, publish_result
from shared.lio_map import RESOLUTION, revision, save_cloud, load_cloud
from shared.memory import WORKER


def connected(c):
    ids = {r[0] for r in c.execute("SELECT id FROM Node WHERE id>0")}
    edges = {k:set() for k in ids}
    for a,b in c.execute("SELECT from_id,to_id FROM Link WHERE from_id>0 AND to_id>0"):
        edges[a].add(b)
        edges[b].add(a)
    todo = [min(ids)]
    while todo:
        i = todo.pop()
        if i in ids:
            ids.remove(i)
            todo.extend(edges[i])
    if ids:
        raise ValueError(f"Disconnected graph: {len(ids)} unlinked nodes")
    return len(edges)


def export(base, library, target):
    meta = json.loads((base/"survey.json").read_text())
    old = revision(base)
    if old != meta["id"] or meta.get("backend") != "RTAB-Map":
        raise ValueError("Expected an RTAB-Map base revision")
    load_cloud(base)
    if target.exists():
        raise FileExistsError(target)
    db = library.resolve()/old/"memory.db"
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:
        folder = Path(folder)
        copy = folder/"snapshot.db"
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as src:
            with closing(sqlite3.connect(copy)) as local:
                src.backup(local)
                count = connected(local)
        log = folder/"session.txt"
        subprocess.run([WORKER, copy, log, folder, str(HEIGHT/2)], stdin=subprocess.DEVNULL,
                       env=dict(os.environ, LD_LIBRARY_PATH=""), check=True, timeout=120)
        lines = log.read_text().splitlines()
        if lines[-1] != "closed" or not lines[-2].startswith(f"export {count} "):
            raise ValueError("Graph export incomplete")
        xyz = np.fromfile(folder/"xyz.bin","<f4").reshape(-1,3)
        keys = np.floor(xyz/.065).astype("<i4").view("V12").ravel()
        xyz = xyz[np.unique(keys,return_index=True)[1]]
        raw = (folder/"grid.bin").read_bytes()
        x,y,h,w = np.frombuffer(raw,"<f8",4)
        grid = OccupancyGrid()
        grid.info.height,grid.info.width = int(h),int(w)
        grid.info.resolution = RESOLUTION
        grid.info.origin.position.x,grid.info.origin.position.y = float(x),float(y)
        grid.info.origin.orientation.w = 1.
        grid.data.frombytes(raw[32:])
        if len(grid.data) != int(h*w) or not set(grid.data) <= {-1,0,100}:
            raise ValueError("Bad grid")
        target.mkdir()
        summary = save_map(target,grid,cloud_sha=save_cloud(target,xyz))
        summary.update(algorithm="FAST-LIO2",backend="RTAB-Map",draft=True,scene=meta["scene"],
                       parent=old,id=revision(target),points=len(xyz),nodes=count,
                       odometryFrames=meta["odometryFrames"])
        publish_result(target,"survey.json",summary)
        print(json.dumps(summary))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for key in ("base","library","target"):
        parser.add_argument(key,type=Path)
    args = parser.parse_args()
    export(args.base,args.library,args.target)
