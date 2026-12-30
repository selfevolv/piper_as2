"""Static routes and browser policy shared by USB pairing and the offline installer."""
from communication.http.local_http import CONNECTION_HEADERS
from runtime.config.runtime_config import ROOT

QUEST = ROOT / "frontend/control/quest"
PAGE = QUEST / "headset"
THREE = ROOT / "dependencies/node/node_modules/three/build"
RENDERERS = ROOT / "frontend/shared/renderers"
MODEL = ROOT / "workstation/assets/as2"
FILES = {
    "/cloud.js": (QUEST / "cloud.js", "text/javascript"),
    "/surround.js": (PAGE / "surround.js", "text/javascript"),
    "/chase.js": (PAGE / "chase.js", "text/javascript"),
    **{"/" + name: (RENDERERS / name, "text/javascript")
       for name in ("rig.js", "voxelLayer.js", "sceneVoxels.js", "potree.js")},
    "/Pass.js": (THREE.parent / "examples/jsm/postprocessing/Pass.js", "text/javascript"),
    "/Potree-LICENSE.txt": (ROOT / "frontend/entries/public/Potree-LICENSE.txt", "text/plain"),
    "/as2/rig.json": (MODEL / "rig.json", "application/json"),
    "/as2/model.bin.gz": (MODEL / "model.bin.gz", "application/gzip"),
    "/as2/LICENSE": (MODEL / "LICENSE", "text/plain"),
    "/": (PAGE / "index.html", "text/html"),
    "/icon.svg": (PAGE / "icon.svg", "image/svg+xml"),
    "/vr.css": (PAGE / "vr.css", "text/css"),
    "/vr.js": (PAGE / "vr.js", "text/javascript"),
    "/vr-peer.js": (PAGE / "vr-peer.js", "text/javascript"),
    **{"/" + name: (THREE / name, "text/javascript")
       for name in ("three.module.min.js", "three.core.min.js")},
}
HEADERS = {
    **CONNECTION_HEADERS,
    # Only the fixed local module aliases in index.html may run inline.
    "Content-Security-Policy": "default-src 'self'; media-src 'self' blob:; "
                               "script-src 'self' 'sha256-vv8kb/i78XknMARrj1CpwzWelTka8so7G/4bXeEGVls='; "
                               "frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
}
