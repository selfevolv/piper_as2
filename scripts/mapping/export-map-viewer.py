"""Package a local AS2 map and trajectory with the existing WebGL viewer."""
import argparse
import base64
import json
from pathlib import Path


def export(folder, dest):
    viewer = Path(__file__).resolve().parents[2] / "frontend/dist/export/viewer.html"
    html = viewer.read_bytes()
    slot = b'id="map-data">null</script>'
    if html.count(slot) != 1:
        raise ValueError("Invalid point cloud export template")
    payload = {}
    for key, name, limit in (("ply", "map.ply", 64), ("json", "trajectory.json", 16)):
        path = folder / name
        if path.stat().st_size > limit * 1024**2:
            raise ValueError("file exceeds preview limit")
        payload[key] = base64.b64encode(path.read_bytes()).decode("ascii")
    with dest.open("xb") as output:
        output.write(html.replace(slot, b'id="map-data">' + json.dumps(payload).encode() + b"</script>"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    export(args.folder, args.output)
