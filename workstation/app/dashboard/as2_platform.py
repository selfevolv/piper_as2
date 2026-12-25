"""Data routes shared by the console and the standalone DDS service."""
from functools import lru_cache
import gzip
from pathlib import Path
from starlette.responses import RedirectResponse
from runtime.config.runtime_config import DASHBOARD_PORT
from app.dashboard.as2_page import workspace
from data.library.bags import catalog
from data.library.resource_store import folders, labels

WEB = Path(__file__).resolve().parents[2]
UI = WEB / "assets"
SENSORS = "/sensors"
DASHBOARD = f"http://127.0.0.1:{DASHBOARD_PORT}"

PIPER_CACHE = WEB.parent / ".cache" / "piper_model"
SENSOR_FILES = {
    "/as2/piper/LICENSE": (PIPER_CACHE / "LICENSE", "text/plain"),
    **{f"/as2/piper/{name}.STL": (PIPER_CACHE / f"{name}.STL", "model/stl")
       for name in ["base_link", "gripper_base", *(f"link{i}" for i in range(1, 9))]},
    "/as2/rig.json": (UI / "as2/rig.json", "application/json"),
    "/as2/LICENSE": (UI / "as2/LICENSE", "text/plain"),
}


@lru_cache(maxsize=1)
def model():
    return gzip.decompress((UI / "as2/model.bin.gz").read_bytes())


SENSOR_HEADERS = {
    "Cross-Origin-Resource-Policy": "same-origin",
    "Content-Security-Policy": "default-src 'self'; img-src 'self' blob:; style-src 'self' 'unsafe-inline'; "
                               "frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
}


def sensor_index(request):
    if request.app.state.server.workspace:
        query = "?" + request.url.query if request.url.query else ""
        return RedirectResponse(DASHBOARD + SENSORS + "/" + query, status_code=302)
    return workspace(request)


def recent_recordings(limit=3):
    names = labels()
    recordings = {}
    for folder in folders("recordings"):
        for item in catalog(folder, None):
            key = item["name"]
            alias, deleted = names.get(key, (None, 0))
            if deleted:
                continue
            if alias:
                item["title"] = alias
            recordings.setdefault(key, item)
    return sorted(recordings.values(), key=lambda row: (row["created"], row["name"]), reverse=True)[:limit]
