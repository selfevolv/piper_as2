"""Shared layout for the onboard controls and the local test dashboard."""

from pathlib import Path


WEB_DIR = Path(__file__).resolve().parent
PAGE = "/before/arm-test/python"
POINTCLOUD_PAGE = "/pointcloud"
POINTCLOUD_VIEWER = "/pointcloud/viewer"
CAMERA_PAGE = "/camera"
HTML = "text/html; charset=utf-8"
JAVASCRIPT = "text/javascript; charset=utf-8"
ASSETS = {
    "/assets/as2.css": ("as2.css", "text/css; charset=utf-8"),
    "/assets/sidebar.css": ("sidebar.css", "text/css; charset=utf-8"),
    "/assets/embedded.js": ("embedded.js", JAVASCRIPT),
    "/assets/as2.js": ("as2.js", JAVASCRIPT),
    "/assets/as2-camera.js": ("as2-camera.js", JAVASCRIPT),
}
PAGE_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    ),
}


def render_page(path, *, dashboard=False, preview=False):
    control_url = "/" if dashboard else PAGE
    active_url = control_url if path in {"/", PAGE} else path
    tabs = [(control_url, "动作控制")]
    if dashboard:
        tabs.insert(0, ("/overview", "监测总览"))
        tabs.extend((
            (POINTCLOUD_PAGE, "点云与状态"),
            (CAMERA_PAGE, "前置相机"),
        ))
    if path == "/overview":
        camera = (WEB_DIR / "camera.html").read_text(encoding="utf-8")
        content = (
            '<div class="overview">' + camera +
            '<iframe class="pointcloud-viewer" src="/pointcloud/viewer" title="点云与机身状态"></iframe></div>'
        )
        script = '<script defer src="/assets/as2-camera.js"></script>'
    elif path == POINTCLOUD_PAGE:
        content = f'<iframe class="pointcloud-viewer" src="{POINTCLOUD_VIEWER}" title="机械狗实时点云"></iframe>'
        script = ""
    elif path == CAMERA_PAGE:
        content = (WEB_DIR / "camera.html").read_text(encoding="utf-8")
        script = '<script defer src="/assets/as2-camera.js"></script>'
    else:
        content = (WEB_DIR / "control.html").read_text(encoding="utf-8")
        script = '<script defer src="/assets/as2.js"></script>'
    return (WEB_DIR / "index.html").read_text(encoding="utf-8").format(
        title=dict(tabs)[active_url], mode="preview" if preview else "device",
        content=content, script=script,
    ).encode()
