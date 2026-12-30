"""Run the existing RTP recorder under the system GStreamer Python, outside Lyrical."""
import json
from pathlib import Path
import sys
from threading import Event, Thread

from visual_survey import calibration, capture


def validate(doc):
    if (doc.get("time_sync", "fixed") != "fixed" or doc.get("capture_only")
            or doc.get("calibrate_camera")):
        raise ValueError("实时 FAST-LIVO2 需要已解算的固定标定和相机到雷达的时间偏移")
    if doc.get("calibration_status") == "estimated":
        raise ValueError("前置相机初始估计不能替代本机标定")
    for field in ("model", "size", "intrinsics", "distortion", "body_from_optical", "offset_ns", "max_skew_ns"):
        if field not in doc:
            raise ValueError("前置相机缺少标定字段 " + field)
    calibration(doc)
    return doc


def profile():
    # Keep an explicitly provisioned trial calibration scoped to this release.
    path = Path(__file__).with_name("trial-camera.json")
    if not path.is_file():
        path = Path("config/fastlivo2-camera.json")
    if not path.is_file():
        raise ValueError("缺少 config/fastlivo2-camera.json，请从本机核验过的标定导出")
    return validate(json.loads(path.read_bytes()))


def export(source, output):
    # convert.py stores the resolved offset beside the camera document. Its
    # original offset field can still be the initialization value.
    info = json.loads(source.read_bytes())
    doc = info["calibration"].copy()
    clock = info.get("clock")
    if doc.get("time_sync") == "openvins":
        if not clock or not clock.get("initialized") or clock["offset_ns"] != info["offset_ns"]:
            raise ValueError("缺少已初始化且匹配该录包的 OpenVINS 时间标定")
        if doc.get("calibrate_camera"):
            for key in ("intrinsics", "distortion", "body_from_optical"):
                if clock.get("camera", {}).get(key) != doc.get(key):
                    raise ValueError("相机标定与该录包的 OpenVINS 结果不符")
            doc["calibration_status"] = "openvins"
    doc.update(offset_ns=info["offset_ns"], time_sync="fixed", calibrate_camera=False,
               source_recording=info["recording"])
    validate(doc)
    with output.open("x", encoding="utf8") as stream:
        json.dump(doc, stream, indent=2, allow_nan=False)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--export":
        export(Path(sys.argv[2]), Path(sys.argv[3]))
        sys.exit(0)
    doc = profile()
    if sys.argv[1] != "--check":
        stop = Event()

        def wait_for_close():
            sys.stdin.buffer.read(1)
            stop.set()

        Thread(target=wait_for_close, daemon=True).start()
        capture(Path(sys.argv[1]), doc, stop, Event())
