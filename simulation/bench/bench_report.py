"""Offline Nav2 trial verdicts and progress. No ROS nodes or device dependencies."""
import json


# Offline localization error at the Nav2 action receipt, in metres.
STATION_LIMIT_M = .04


def assess_stations(row, yaw_limit):
    row.update(stationLimitM=STATION_LIMIT_M, stationYawLimitRad=yaw_limit)
    for metric, limit in (("maxStationErrorM", STATION_LIMIT_M), ("maxStationYawRad", yaw_limit)):
        value = row[metric]
        if value is not None and not value <= limit:
            row["passed"] = False
            row.setdefault("failure", f"{metric} {value} exceeds {limit}")
            return


def rejected_goal(row):
    return row["phase"] == "blocked" and row.get("failure") == "没有可通行路径，请另选目标"


def outcome(row):
    """Baseline verdict, before any dynamics-specific standing assessment."""
    if row["contacts"]:
        return False
    if row["case"] == "T14":
        return rejected_goal(row) and row["distance"] == 0
    return (row["phase"] == "arrived" and not row.get("failure") and row["error"] < .28
            and (row["yaw"] is None or row["yaw"] < .22))


def write_batch(batch, results, planned):
    # Keep passRate relative to recorded trials for existing report readers.
    passed = sum(row["passed"] for row in results)
    trials = len(results)
    summary = dict(planned=planned, trials=trials, passed=passed,
                   complete=trials == planned, passRate=passed/trials if trials else None)
    (batch/"report.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf8")
    (batch/"summary.json").write_text(json.dumps(summary), encoding="utf8")
