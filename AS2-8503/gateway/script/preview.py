"""Offline geometry fixture for the dashboard. No device dependencies."""

from random import Random
from struct import pack
from time import monotonic


def sample_room():
    rng = Random(42)
    points = bytearray()
    for _ in range(8500):
        x = rng.uniform(-4, 4)
        y = rng.uniform(-3, 3)
        z = rng.uniform(-0.6, 2.2)
        points.extend(pack("<fff", x, y, -0.6))
        if abs(x - 1) > 0.6 or z > 1.5:
            points.extend(pack("<fff", x, 3, z))
        points.extend(pack("<fff", -4, y, z))
        points.extend(pack("<fff", x * 0.16 + 2, y * 0.22, 0.3))
    return bytes(points)


def serve_preview(server_type, frame_type, port):
    with server_type(port, "demo/cloud", "demo/state") as server:
        server.preview = True
        server.demo_frame = frame_type(1, monotonic(), "demo_lidar", sample_room())
        server.demo_state = {
            "stamp": {"sec": 12, "nanosec": 420000000},
            "position": [1.24, -0.37, 0.42],
            "imu_state": {
                "rpy": [0.01, -0.02, 0.78],
                "gyroscope": [0, 0, 0],
                "accelerometer": [0, 0, 9.81],
            },
        }
        print(f"Offline preview: http://127.0.0.1:{port}/overview", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
