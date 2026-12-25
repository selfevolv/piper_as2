"""Merge a local Foxy discovery transcript with read-only DDS reports. Never export payloads."""

import argparse, csv, json
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
CACHE = BASE / ".cache/sensors"


def load(file):
    return json.loads(file.read_text(encoding="utf-8-sig"))


def graph(trace):
    for item in trace.split("TOPIC ")[1:]:
        yield json.JSONDecoder().raw_decode(item)[0]


def emit(trace, wired, wifi, bridge, output):
    entries = {topic: (types, pubs) for topic, types, pubs in graph(trace)}
    for key, pubs in wifi["observed"].items():
        entries.setdefault(key[2:], ([pubs[0]["type"]], []))
    output.parent.mkdir(exist_ok=True, parents=True)
    with output.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            "ROS2,DDS,图中类型,实际DDS发布类型,DDS发布进程,ROS图发布者,传输,发布端QoS,有线绑定Hz,无线Hz,无线帧数,无线CDR_Mbps,无线最大间隔ms,时间戳,坐标系,字段检查,无线状态,Zenoh接收Hz,Zenoh解码错误,SLAM用途".split(
                ","
            )
        )
        for topic, (types, ros) in sorted(entries.items()):
            k = "rt" + topic
            pubs = wifi["observed"].get(k, [])
            m = wifi["metrics"].get(k, {})
            b = bridge.get("metrics", {}).get(k, {})
            selected = k in wifi["selected"]
            status = "尚未验证"
            if m:
                status = "有数据但字段异常" if m["invalid"] or m["errors"] else "实测正常"
            elif pubs and selected:
                status = "已发现但无数据"
            elif not pubs and not ros:
                status = "未发现发布者"
            elif not selected:
                status = "当前接口不支持" if "voxel_map" in k else "尚未验证"
            qos = []
            for e in pubs:
                q = e["qos"]
                qos.append(
                    "/".join(
                        [
                            q["Reliability"]["kind"],
                            q["Durability"]["kind"],
                            str(q.get("History", {}).get("kind", "?"))
                            + " "
                            + str(q.get("History", {}).get("depth", "")),
                        ]
                    )
                )
            use = "未验证"
            if "cloud_livox" in k:
                use = "候选，需校时、外参与连续性复验"
            if "imu_livox" in k:
                use = "仅加速度和角速度，需标定"
            if "sportmodestate" in k:
                use = "时间戳为零，不能直接融合"
            if "lowstate" in k and m:
                use = "需映射 tick"
            if not selected:
                use = "不接入"
            w.writerow(
                [
                    topic,
                    k,
                    "|".join(types),
                    "|".join(sorted({e["type"] for e in pubs})) or "未发现",
                    "|".join(sorted({e["process"] for e in pubs})) or "未发现",
                    "|".join(ros or []) or "未发现",
                    "DDS/RTPS" if pubs else "仅ROS图",
                    "|".join(sorted(set(qos))) or "未知",
                    wired["metrics"].get(k, {}).get("mean_hz", "未收到" if selected and pubs else "未验证"),
                    m.get("mean_hz", ""),
                    m.get("frames", 0 if selected and pubs else ""),
                    m.get("mean_mbps", ""),
                    m.get("max_gap_ms", ""),
                    m.get("stamp_kind", "未测"),
                    m.get("frame") or "未知",
                    "、".join(m.get("issues", [])) or ("通过抽样检查" if m else "未测"),
                    status,
                    b.get("mean_hz", "未测或未收到"),
                    b.get("errors", ""),
                    use,
                ]
            )
    print(len(entries), "ROS graph names,", len(wifi["observed"]), "DDS publications by topic")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--trace", type=Path, default=CACHE / "jetson-current.txt")
    p.add_argument("--wifi", type=Path, default=CACHE / "wifi-5min.json")
    p.add_argument("--wired", type=Path, default=CACHE / "wired-normal.json")
    p.add_argument("--bridge", type=Path, default=CACHE / "bridge-steady.json")
    p.add_argument("--out", type=Path, default=CACHE / "topics.csv")
    a = p.parse_args()
    emit(a.trace.read_text(encoding="utf-8-sig"), load(a.wired), load(a.wifi), load(a.bridge), a.out)
