"""Isolated Lyrical trials. Use run-offline.sh --lyrical nav-bench."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

import rclpy
from bench_cadence import cadence, udp6_delta, udp6_errors
from geometry_msgs.msg import TwistStamped

from bench_report import assess_stations, outcome, rejected_goal, write_batch
from bench_courses import Course, WIDTHS, survey
from as2_localization.tracking import experimental
from as2_localization.localization_config import filter_mode
from shared.lio_map import revision
from as2_localization.runtime import isolated_ros, services

ROOT = Path(__file__).resolve().parents[2]
CASES = {
    "T01": [[1., 0., 0.]], "T02": [[0., 1.65, 0.]], "T03": [[1., -1., None]],
    "T04": [[-1.4, 0., 0.]], "T05": [[0., 0., math.pi/2]],
    "T11": [[1., 0., -math.pi/2]], "T11-angle": [[1., 0., .21]],
    "T12": [[0., .85, None], [0., 1.65, None]],
    "T13": [[0., 1.8, 0.]], "T14": [[2., 0., 0.]],
}
COURSES = ["T06", "T07", *WIDTHS, "T09", "T10"]


def git(*args):
    return subprocess.check_output(["git", "-C", ROOT, *args])


def trial(case, options, work):
    candidates = options.candidates
    from as2_localization.mission import Mission, SCENE, ZERO
    from as2_localization.tracking import configure

    terrain = None
    plant = handoff = None
    if getattr(options, "scene", None):
        terrain, points = options.scene
        source = survey(terrain)
    elif getattr(options, "candidate_map", None):
        source = Path(options.candidate_map)
        points = CASES[case]
    elif getattr(options, "frontier", False):
        source, plant, handoff = survey(None, [(0.,0.)], work/"boot")
        points = [[0.,0.,None]]
    elif case in COURSES:
        terrain = Course(case)
        if options.handoff:
            source, plant, handoff = survey(terrain, terrain.survey, work/"survey")
        else:
            source = survey(terrain)
        points = [terrain.goal]
    else:
        source = survey(None)
        points = CASES[case]
    files = ["room.pgm", "room.yaml", "survey.json", "fastlio.pcd", "mapping.yaml"]
    if getattr(options, "candidate_map", None):
        files.remove("mapping.yaml")
    else:
        shutil.copyfile(source/"fastlio_mapping.log", work/"survey-fastlio.log")
    for name in files:
        shutil.copyfile(source/name, work/name)
    meta = json.loads((work/"survey.json").read_text())
    if meta["id"] != revision(work) or meta["scene"] != (terrain.version if terrain else SCENE):
        raise ValueError("Map fingerprint mismatch")

    def setup(programs, params):
        configure(programs, params)
        local = params["local_costmap"]["local_costmap"]["ros__parameters"]
        if options.local_resolution is not None:
            local["resolution"] = options.local_resolution
        if options.scaling is not None:
            for key in ("global_costmap", "local_costmap"):
                params[key][key]["ros__parameters"]["inflation_layer"]["cost_scaling_factor"] = options.scaling
        result.update(localResolution=local["resolution"], costScaling=local["inflation_layer"]["cost_scaling_factor"])

    unitree_start = options.start and os.getenv("AS2_SIM_BASE") == "unitree"
    if unitree_start:
        from as2_localization.unitree_arena import UnitreeArena
        plant = UnitreeArena(terrain, options.start)
    node = Mission("localization", work, terrain, plant)
    if handoff:
        node.resume_survey(handoff)
    start_travel = node.plant.travel
    dynamics = hasattr(node.plant, "truth")
    if dynamics:
        node.plant.truth.clear()
        node.plant.applied.clear()
    if options.hint:
        node.lio.hint = tuple(options.hint)
    if options.start and not unitree_start:
        import mujoco
        node.plant.d.qpos[:] = options.start
        mujoco.mj_forward(node.plant.model, node.plant.d)
        if node.plant.d.ncon:
            node.destroy_node()
            raise ValueError("Test start intersects an obstacle")
    trace, commands, cycles, outputs, delivery = [], [], [], [], []

    def observe(msg, topic, info):
        if topic == "cmd_vel_nav":
            stamp = msg.header.stamp
            outputs.append([node.iteration, time.monotonic(), stamp.sec+stamp.nanosec*1.e-9])
            delivery.append([info["source_timestamp"], info["received_timestamp"], time.time_ns()])
        v = msg.twist
        commands.append([node.iteration, topic, v.linear.x, v.linear.y, v.angular.z])

    for key in ("cmd_vel_nav", "cmd_vel_smoothed", "cmd_vel"):
        node.create_subscription(TwistStamped, key, lambda m, info, k=key: observe(m, k, info), 20)
    result = dict(case=case, profile=options.profile, mapping=options.mapping, map=meta["id"], scene=meta["scene"],
                  points=points, revision=git("rev-parse", "HEAD").decode().strip())
    ready_errors = request_frame = None
    with services(node, work, setup) as children:
        def until(predicate, limit=450):
            for _ in range(limit):
                if predicate():
                    return
                if any(p.poll() is not None for p in children):
                    raise RuntimeError("Nav2 exited")
                moving = node.phase == "running" and node.iteration-node.received < 4
                started = time.monotonic()
                node.advance(node.vel if moving or node.phase == "manual" else ZERO)
                advanced = time.monotonic()
                if node.released is not None:
                    # A free-base step can overlap the remaining dispatch
                    # window once both Nav2 and the final monitor have replied.
                    deadline = node.released+.030
                    if dynamics and node.phase == "running":
                        while (time.monotonic() < deadline and
                               (node.received != node.iteration or not outputs or
                                outputs[-1][0] != node.iteration or not commands or
                                commands[-1][0] != node.iteration or commands[-1][1] != "cmd_vel")):
                            rclpy.spin_once(node, timeout_sec=.001)
                    else:
                        node.spin_to(deadline)
                    # Give a late control pipeline a bounded chance to drain
                    # before starting the next scan on the same executor.
                    if (node.phase == "running" and outputs
                            and outputs[-1][0] == node.iteration-1):
                        node.spin_to(node.released+.045)
                else:
                    end = advanced+.064
                    while time.monotonic() < end:
                        rclpy.spin_once(node, timeout_sec=.005)
                node.update()
                if node.lio.marks:
                    marks = (started, *node.lio.marks, advanced, time.monotonic())
                    cycles.append([node.iteration, node.phase, started,
                                   *[round((b-a)*1000, 4) for a,b in zip(marks, marks[1:])],
                                   node.lio.raw_ns, node.lio.last, node.released, node.pacing_ms, *node.lio.pair_ms])
                if candidates and node.candidates and "candidateSample" not in result:
                    result["candidateSample"] = node.candidates
                trace.append([node.iteration, node.phase, *node.plant.d.qpos.tolist(),
                              *node.plant.d.sensordata[[0, 1, 5]].tolist(), *node.position()])
                if node.phase == "blocked":
                    if node.explorer and node.explorer.active and node.evaluation is None:
                        continue  # Explore Lite can request a different unexecuted preview.
                    raise RuntimeError(node.note)
            raise TimeoutError(node.phase)

        try:
            until(lambda: node.phase == "ready")
            ready_errors = udp6_errors()
            if dynamics:
                request_frame = len(node.plant.truth)
            result.update(registrationSource=node.lio.source, registrationHint=options.hint, initialEstimate=node.position(), initialTruth=node.plant.d.qpos.tolist(),
                          mapPoints=meta["points"], surveyFrames=meta["odometryFrames"])
            if getattr(options, "resume_exploration", False):
                node.process(dict(op="patrol", waypoints=points))
                until(lambda: node.phase == "preview")
                node.process(dict(op="go"))
                until(lambda: node.phase == "running")
                node.process(dict(op="pause"))
                until(lambda: node.stationary() and node.done.done())
                result.update(total=len(points), startTick=node.iteration)
                original = [list(p) for p in node.waypoints]
                node.process(dict(op="explore"))
                until(lambda: node.phase == "preview" or not node.explorer.active, 100)
                if node.phase != "preview":
                    raise RuntimeError(node.note or "No reachable frontier")
                result["excursion"] = node.goal
                node.process(dict(op="go"))
                until(lambda: node.phase == "paused", 700)
                if not node.explorer.visited or original != node.waypoints:
                    raise RuntimeError("Interrupted patrol did not restore")
                result["restored"] = node.waypoints
                node.process(dict(op="resume"))
                until(lambda: node.phase == "arrived", 1200)
            if getattr(options, "loss", False):
                original = node.lio.locator.locate
                node.lio.locator.locate = lambda *args, **kwargs: None
                before = node.plant.travel
                until(lambda: not node.has_localization(), 35)
                count = node.lio.memory.sent if node.lio.memory else None
                node.process(dict(op="plan", goal=points[0]))
                end = node.iteration+10
                until(lambda: node.iteration >= end)
                if (node.phase != "ready" or node.goal or node.plant.travel != before or
                        (node.lio.memory and node.lio.memory.sent != count)):
                    raise RuntimeError("Loss lockout failed")
                node.lio.locator.locate = original
                start = time.monotonic()
                node.process(dict(op="relocalize"))
                until(lambda: node.phase == "ready")
                result.update(recoveredS=time.monotonic()-start, recoveredPose=node.position())
            if case == "T09":
                node.process(dict(op="crate", point=[2.25, 0.]))
            if not getattr(options, "resume_exploration", False):
                if getattr(options, "frontier", False):
                    node.process(dict(op="explore"))
                    until(lambda: node.phase == "preview" or not node.explorer.active, 100)
                    if node.phase != "preview":
                        raise RuntimeError(node.note or "No reachable frontier")
                    points[0] = list(node.goal)
                    result["frontier"] = node.goal
                elif len(points) > 1:
                    node.process(dict(op="patrol", waypoints=points, candidates=candidates, loops=2 if case == "T12" else 1))
                else:
                    node.process(dict(op="plan", goal=points[0], candidates=candidates))
                until(lambda: node.phase == "preview")
                result["plan"] = node.path_xy
                (work/"costmaps.json").write_text(json.dumps({
                    key: node.dirty.get(key) for key in ("global", "local")}))
                result["startTick"] = node.iteration
                result["total"] = len(points)*node.loops
                node.process(dict(op="go", planner=getattr(options, "planner", "nav2")))
                if case in ("T10", "T13"):
                    until(lambda: node.plant.travel-start_travel > .18)
                    if case == "T10":
                        node.process(dict(op="crate", point=[2.25, 0.]))
                        if node.plant.crate is None:
                            raise RuntimeError("Temporary obstacle was rejected")
                        remove_at = node.iteration + 35
                        until(lambda: node.iteration >= remove_at and node.phase == "running")
                        node.process(dict(op="crate", point=None))
                    else:
                        node.process(dict(op="pause"))
                        until(lambda: node.stationary() and (node.scan_route or node.done.done()))
                        node.process(dict(op="drive", velocity=[.1, 0., 0.], gait="trot", down=False))
                        if node.phase != "manual":
                            raise RuntimeError("takeover failed")
                        stop = node.iteration+3
                        until(lambda: node.iteration >= stop)
                        node.process(dict(op="pause"))
                        until(node.stationary)
                        node.process(dict(op="resume"))
                until(lambda: node.phase == "arrived", 1200)
        except (RuntimeError, TimeoutError) as error:
            result["failure"] = str(error)
        x, y, a = node.plant.d.qpos
        result["completed"] = (result["total"] if node.phase == "arrived" else
                               (node.loop_number-1)*len(points)+node.completed)
        result.update(phase=node.phase, contacts=node.plant.contacts, distance=node.plant.travel-start_travel,
                      error=math.dist((x, y), points[-1][:2]),
                      yaw=None if points[-1][2] is None else abs(math.remainder(a-points[-1][2], math.tau)))
        logs = node.controller_log.parent
        log = node.controller_log.read_text(errors="replace")
        monitor = (logs/"collision_monitor.log").read_text(errors="replace")
        result["monitorStops"] = monitor.count("Robot to stop due to")
        result["invalidSourceStops"] = monitor.count("Robot to stop due to invalid source")
        result["missedRateWarnings"] = log.count("Control loop missed its desired rate")
        config = (work/"localization.yaml").read_text().replace(str(work), "<work>")
        result["configSha256"] = hashlib.sha256(config.encode()).hexdigest()
        result.update(odometryFrames=node.lio.iteration, registrations=node.lio.matches)
        if candidates and not result.get("candidateSample"):
            result["failure"] = "No MPPI candidate sample received"
        result["passed"] = outcome(result)
        if dynamics and node.plant.truth:
            import numpy as np
            from as2_localization.physical_score import summarize, motion, rejection, STAND, VERSION
            result.update(legacyPassed=result["passed"], scoreVersion=VERSION)
            plant = node.plant
            if case == "T14" and request_frame is not None:
                # Observe the same blocked state, without issuing a new goal or
                # substituting a stop for a command generated by the controller.
                rejected = rejected_goal(result)
                if rejected:
                    for _ in range(50):
                        node.advance(node.vel)
                        node.spin_to(node.released+.030)
                        node.update()
                window = plant.truth[request_frame:]
                if len(window) >= 50:
                    stats = motion(np.concatenate(window[-50:]))
                    result["standing"] = stats
                    result["refusal"] = rejection(stats, rejected and node.phase == "blocked",
                                                   commands, plant.applied, plant.contacts, STAND)
                    result["passed"] = result["refusal"]["passed"]
                else:
                    result["passed"] = False
            samples = np.concatenate(plant.truth)
            result["physical"] = summarize(samples, plant.applied)
            np.savez_compressed(work/"scoring.npz", truth=samples, applied=plant.applied)
        if getattr(node, "evaluation", None):
            metrics = node.evaluation.report(node.position(), node.goal, node.plant.contacts)["evaluation"]
            result["metrics"] = list(metrics)
            result.update(metrics)
            if not experimental() and node.phase == "arrived":
                assess_stations(result, node.nav_params["yaw_goal_tolerance"]["value"])
        if points[-1][2] is None:
            result["yawErrorRad"] = None
        result["motionS"] = .1*sum(t[1] in ("starting", "running", "braking") for t in trace)
        result["integrated"] = dict(lateralM=.1*sum(abs(t[6]) for t in trace),
                                    reverseM=.1*sum(max(-t[5], 0.) for t in trace),
                                    rotationRad=.1*sum(abs(t[7]) for t in trace))
        if node.scan_route:
            result["scanPlanMs"] = node.scan_route.durations
            result["planner"] = "scan"
        if cycles:
            result["udp6ErrorsAfterReady"] = udp6_delta(ready_errors, udp6_errors())
            result["cadence"] = cadence(log, outputs, scan=bool(node.scan_route))
            (work/"cadence.json").write_text(json.dumps(dict(
                columns=["tick", "phase", "steadyS", "sensorMs", "sendMs", "lioWaitMs", "convertMs",
                         "registerMs", "projectMs", "publishIncludingPaceMs", "dispatchMs", "rawNs", "frameNs", "releaseS", "paceMs",
                         "odomArrivalMs", "cloudArrivalMs"], cycles=cycles,
                delivery=delivery, deliveryColumns=["sourceNs", "receivedNs", "callbackNs"],
                nav=outputs, navColumns=["tick", "steadyS", "rosStampS"])))
        (work/"trace.json").write_text(json.dumps(dict(trace=trace, commands=commands)))
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="*")
    parser.add_argument("--restore", help="repeat the options of a previous batch in this runtime")
    parser.add_argument("--mapping", choices=["fastlio"], default="fastlio")
    parser.add_argument("--handoff", action="store_true", help="fresh round-trip course survey, stationary reload")
    parser.add_argument("--hint", type=float, nargs=3, metavar=("X", "Y", "YAW"),
                        help="optional independent coarse map pose for repetitive geometry, still requires ICP")
    parser.add_argument("--start", type=float, nargs=3, metavar=("X", "Y", "YAW"),
                        help="displace only the simulated plant before blind FAST-LIO map registration")
    parser.add_argument("--profile", choices=["C"], default="C")
    parser.add_argument("--loss", action="store_true", help="T01 reject registration until loss, then reacquire")
    parser.add_argument("--resume-exploration",action="store_true",
                        help="pause a T12 patrol, visit a frontier and resume the patrol")
    parser.add_argument("--candidate-map", help="validate a separate exported indoor candidate on T01")
    parser.add_argument("--planner", choices=("nav2","scan"), default="nav2")
    parser.add_argument("--frontier", action="store_true", help="Explore Lite from the initial scan on T01")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--candidates", action="store_true")
    variables = parser.add_mutually_exclusive_group()
    variables.add_argument("--local-resolution", type=float, choices=[.01, .02, .025, .05])
    variables.add_argument("--scaling", type=float, help="isolated cost_scaling_factor trial")
    parser.add_argument("--reason", help="hypothesis for this candidate")
    args = parser.parse_args()
    if os.getenv("AS2_SAM_SURVEY") == "1" and (os.getenv("AS2_RTAB_SURVEY") == "1" or os.getenv("AS2_MEMORY_DIR")):
        parser.error("SAM is an isolated survey comparison. Disable RTAB-Map and persistent memory.")
    modes = {k: os.getenv(k, "") for k in ("AS2_SAM_SURVEY", "AS2_RTAB_SURVEY", "AS2_SIM_BASE")}
    modes["AS2_NAV_PROFILE"] = "experimental" if experimental() else "onboard"
    modes["AS2_EKF"] = filter_mode()
    sources = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
               for p in [*Path(__file__).parent.glob("*bench*.py"),
                         *(ROOT/"shared").glob("*.py"),
                         *(ROOT/"simulation/src/as2_localization/as2_localization").glob("*.py"),
                         *(Path(os.environ["CONDA_PREFIX"])/"share/nav2_bt_navigator/behavior_trees").glob("navigate*.xml"),
                         ROOT/"simulation/bench/timed_mppi.cpp"]}
    for path in ("navigation/config/navigation.yaml", "navigation/config/navigation.yaml.sha256",
                 "navigation/config/configuration.json", "navigation/stack/nav_launch.py",
                 "navigation/config/navigate.xml", "navigation/config/navigate-free.xml",
                 "mapping/fastlio/fastlio.yaml", "mapping/localization/ekf.yaml", "mapping/localization/nav_sensors.py"):
        sources[path] = hashlib.sha256((ROOT/"onboard"/path).read_bytes()).hexdigest()
    if modes["AS2_SIM_BASE"] == "unitree":
        if os.getenv("AS2_SIM_CMU"):
            sources["cmu/live"] = hashlib.sha256(Path(os.environ["AS2_SIM_CMU"]).read_bytes()).hexdigest()
        from as2_localization.unitree_arena import DEPS
        for path in (DEPS/"unitree-as2", DEPS/"revisions.txt", ROOT/"simulation/build/build-unitree.sh",
                     ROOT/"simulation/bench/unitree_bench.cpp", ROOT/"simulation/src/as2_localization/as2_localization/as2_walk.py"):
            sources[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    if modes["AS2_SAM_SURVEY"] == "1":
        from as2_localization.sam_survey import ROOT as sam
        for path in (sam/"manager", sam/"slam_config.yaml", ROOT/"simulation/build/build-sam.sh",
                     ROOT/"simulation/experiments/sam/replay.cpp"):
            if not path.is_file():
                parser.error(f"build the isolated SAM worker first, missing {path.name}")
            sources[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    if modes["AS2_EKF"] != "off":
        ekf = Path(os.environ["CONDA_PREFIX"])/"lib/robot_localization/ekf_node"
        if not ekf.is_file():
            parser.error("robot_localization is missing in this environment")
        sources[ekf.name] = hashlib.sha256(ekf.read_bytes()).hexdigest()
    lock = hashlib.sha256((ROOT/"simulation/build/lyrical-linux-64.lock").read_bytes()).hexdigest()
    if args.restore is not None:
        if not args.restore or not all(c.isalnum() or c in "-_" for c in args.restore):
            parser.error("invalid batch name")
        saved = json.loads((Path.cwd()/args.restore/"version.json").read_text())
        if saved.get("modes", {}) != modes:
            parser.error("survey or odometry selection changed since this batch")
        if saved["source"] != sources or saved["lock"] != lock:
            parser.error("source revision changed, use the recorded commit to reproduce")
        args = argparse.Namespace(**saved["options"])
        if args.local_resolution is not None and args.local_resolution not in (.01, .02, .025, .05):
            parser.error("invalid local grid resolution")
        if saved.get("timing") in ("0", "1"):
            os.environ["AS2_MPPI_TIMING"] = saved["timing"]
    if not experimental() and (args.local_resolution is not None or args.scaling is not None
                               or args.planner == "scan" or args.frontier or args.resume_exploration
                               or modes["AS2_SAM_SURVEY"] == "1" or modes["AS2_RTAB_SURVEY"] == "1"):
        parser.error("experimental trials require AS2_NAV_PROFILE=experimental")
    if getattr(args, "resume_exploration", False):
        if args.cases != ["T12"]:
            parser.error("--resume-exploration requires T12")
        os.environ["AS2_EXPLORE"] = "1"
    if getattr(args, "candidate_map", None) and (args.cases != ["T01"] or args.frontier or
            args.start or args.hint or not Path(args.candidate_map).is_absolute()):
        parser.error("--candidate-map requires an absolute path and T01 without a prior")
    if getattr(args, "loss", False) and (args.cases != ["T01"] or args.frontier or args.hint or args.start):
        parser.error("--loss requires T01 without a prior or exploration")
    if getattr(args, "frontier", False):
        if args.cases != ["T01"] or args.start or args.hint:
            parser.error("--frontier requires isolated T01 without a preset or hint")
        if os.getenv("AS2_RTAB_SURVEY") != "1" or not os.getenv("AS2_MEMORY_DIR"):
            parser.error("--frontier requires RTAB-Map and persistent memory")
        os.environ["AS2_EXPLORE"] = "1"
    if args.mapping != "fastlio" or args.profile != "C":
        parser.error("only FAST-LIO2 navigation trials are supported")
    if args.handoff and (args.hint or args.start or any(c not in COURSES for c in args.cases)):
        parser.error("--handoff requires courses without --hint or --start")
    if args.hint and not all(map(math.isfinite, args.hint)):
        parser.error("--hint requires a finite pose")
    if args.start and not all(map(math.isfinite, args.start)):
        parser.error("--start requires a finite pose")
    if not args.cases or any(c not in [*CASES, *COURSES] for c in args.cases):
        parser.error("choose from " + ", ".join([*CASES, *COURSES]))
    if args.local_resolution is not None and not args.reason:
        parser.error("local costmap trials require --reason")
    if args.scaling is not None and (not args.reason or not 0 < args.scaling <= 10):
        parser.error("cost scaling trials require --reason and a value in (0, 10]")
    if args.candidates and "T14" in args.cases:
        parser.error("T14 does not start a controller")
    if os.environ.get("AS2_NAV_BENCH") != "1" or args.repeat < 1:
        parser.error("requires isolated benchmark launcher and positive repeat count")
    from as2_localization.lio_bridge import BINARY
    lio_build = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in
                 (BINARY, ROOT/"onboard/mapping/fastlio/fastlio.yaml")}
    if args.restore and saved.get("lioBuild") != lio_build:
        parser.error("FAST-LIO2 binary or JT128 configuration changed")
    batch = Path(tempfile.mkdtemp(prefix=args.profile+"-", dir=Path.cwd()))
    print(batch)
    (batch/"version.json").write_text(json.dumps(dict(
        options=vars(args), modes=modes, head=git("rev-parse", "HEAD").decode().strip(),
        lock=lock, source=sources, lioBuild=lio_build, timing=os.getenv("AS2_MPPI_TIMING")
    ), indent=2))
    planned = len(args.cases) * args.repeat
    results = []
    for _ in range(args.repeat):
        for case in args.cases:
            work = batch/f"{len(results):03}-{case}"
            work.mkdir()
            before = udp6_errors()
            try:
                with isolated_ros():
                    row = trial(case, args, work)
            except Exception as exc:
                row = dict(case=case, mapping=args.mapping, passed=False, failure=repr(exc))
                if (work/"survey.json").exists():
                    row["map"] = json.loads((work/"survey.json").read_text())["id"]
            crashes = [p.stem for p in work.glob("*.log") if any(x in p.read_text(errors="replace")
                       for x in ("Segmentation fault", "Aborted (Signal sent"))]
            if crashes:
                row.update(passed=False, processCrashes=crashes)
            row["udp6Errors"] = udp6_delta(before, udp6_errors())
            results.append(row)
            print({k: v for k, v in row.items() if k not in ("plan", "candidateSample")})
            write_batch(batch, results, planned)
    return int(not all(row["passed"] for row in results))


if __name__ == "__main__":
    sys.exit(main())
