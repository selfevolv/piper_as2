"""Vite entry points and isolated bundle directory for loopback services."""
import mimetypes
import re

from starlette.responses import FileResponse
from starlette.staticfiles import StaticFiles
from runtime.config.runtime_config import DIST


PAGE = "/before/arm-test/python"
POINTCLOUD_PAGE = "/pointcloud"
POINTCLOUD_VIEWER = "/pointcloud/viewer"
CAMERA_PAGE = "/camera"

# Python 3.10 and Windows registry entries may choose application/javascript.
mimetypes.add_type("text/javascript", ".js")


class Bundles(StaticFiles):
    def lookup_path(self, path):
        # Keep Vite source maps, dotfiles, nested paths and NTFS streams private.
        if not re.fullmatch(r"[\w-][\w.-]*\.(?:css|js)|as2-[\w-]+\.svg", path):
            return "", None
        return super().lookup_path(path)


def workspace(request):
    return FileResponse(DIST / "index.html", media_type="text/html")


def viewer(request):
    return FileResponse(DIST / "viewer.html", media_type="text/html", headers={
        "Content-Security-Policy": "default-src 'self'; frame-ancestors 'self'; base-uri 'none'"
    })


PAGE_HEADERS = {
    # Three's GLTFLoader uses object URLs for images embedded in local GLBs.
    "Content-Security-Policy": (
        "default-src 'self'; connect-src 'self' blob:; img-src 'self' blob:; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    ),
}
