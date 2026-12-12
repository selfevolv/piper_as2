"""Read the front camera through the Unitree videohub service."""

import logging
from threading import Lock
from time import monotonic


CAMERA_FRAME = "/api/camera/frame"
CAMERA_PORT = 8767


class CameraUnavailable(Exception):
    pass


def make_camera_client(interface):
    from unitree_sdk2py.core.channel import ChannelFactoryInitialize
    from unitree_sdk2py.go2.video.video_client import VideoClient

    ChannelFactoryInitialize(0, interface)
    client = VideoClient()
    client.SetTimeout(0.75)
    client.Init()
    return client


class Camera:
    def __init__(self, interface, client_factory=make_camera_client):
        self._interface = interface
        self._client_factory = client_factory
        self._client = None
        self._capture = Lock()
        self._latest = None

    def frame(self):
        if not self._capture.acquire(blocking=False):
            latest = self._latest
            if latest is not None and monotonic() - latest[0] <= 0.5:
                return latest[1]
            raise CameraUnavailable("相机正在读取，请稍候")
        try:
            if self._client is None:
                self._client = self._client_factory(self._interface)
            code, sample = self._client.GetImageSample()
            if code != 0:
                raise CameraUnavailable("相机取帧失败（SDK {}）".format(code))
            image = bytes(sample) if sample is not None else b""
            if not image.startswith(b"\xff\xd8") or not image.endswith(b"\xff\xd9"):
                raise CameraUnavailable("相机未返回完整 JPEG")
            self._latest = (monotonic(), image)
            return image
        except CameraUnavailable:
            raise
        except Exception as exc:
            logging.warning("AS2 camera request failed: %s", exc)
            raise CameraUnavailable("相机暂不可用") from exc
        finally:
            self._capture.release()
