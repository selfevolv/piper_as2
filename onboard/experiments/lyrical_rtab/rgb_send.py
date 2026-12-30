"""Read immutable native frames from a requested sequence over OpenSSH."""
import json
import os
from pathlib import Path
import re
import select
import shutil
import sys


def serve(job, first):
    if not re.fullmatch(r"record-[0-9a-f]{12}", job) or first < 1:
        raise ValueError("Invalid RGB cursor")
    folder = Path.home() / "as2_platform" / "maps" / (job+".rgb")
    if not folder.is_dir() or folder.is_symlink():
        raise FileNotFoundError(job)
    os.nice(10)
    output = sys.stdout.buffer
    seq = first
    while True:
        # TCP backpressure affects only this reader. No queue in the mapper.
        path = folder / (str(seq)+".lz4")
        if path.is_file() and not path.is_symlink():
            with path.open("rb") as frame:
                shutil.copyfileobj(frame, output)
            output.flush()
            seq += 1
        elif (folder/"complete").is_file():
            last, stamp, points = map(int, (folder/"head").read_text().split())
            if seq <= last and path.is_file():
                continue
            if seq != last + 1:
                raise ValueError("Incomplete native RGB archive")
            output.write(b"DONE%d %d %d\n" % (last, stamp, points))
            output.flush()
            return
        else:
            log = folder.parent.parent / "logs" / (job+".json")
            state = json.loads(log.read_bytes())
            if state.get("error") or state["phase"] in ("failed", "ready", "recorded"):
                # A second check closes the race with the producer's last rename.
                if path.is_file() or (folder/"complete").is_file():
                    continue
                output.write(b"HALT")
                output.flush()
                return
            if select.select([sys.stdin], [], [], .04)[0]:
                return


if __name__ == "__main__":
    serve(sys.argv[1], int(sys.argv[2]))
