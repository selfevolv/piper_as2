"""Lyrical actions for an operator-ordered patrol on the current simulated map."""
import json
import math
import os

from geometry_msgs.msg import PoseStamped
from nav2_msgs.action import ComputeAndTrackRoute, ComputePathToPose, ComputePathThroughPoses, ComputeRoute, NavigateToPose
from nav_msgs.msg import Trajectory
from rclpy.action import ActionClient
from rclpy.parameter import Parameter
from rclpy.parameter_client import AsyncParameterClient
from visualization_msgs.msg import Marker, MarkerArray
from rclpy.qos import DurabilityPolicy, QoSProfile
from std_msgs.msg import Bool

from .tracking import experimental


def pose(point):
    x, y, heading = point
    p = PoseStamped()
    p.header.frame_id = "map"
    p.pose.position.x, p.pose.position.y = float(x), float(y)
    p.pose.orientation.z, p.pose.orientation.w = math.sin(heading/2), math.cos(heading/2)
    return p


def wait_for(future):
    # Yield to the sensor, stop and heartbeat loop on every simulation tick.
    while not future.done():
        yield
    return future.result()


def action_failure(response, message):
    result = response.result
    plan = ComputePathToPose.Result
    through = ComputePathThroughPoses.Result
    # Smac 1.5.2 can return START_OCCUPIED for a one-iteration search
    # failure in a free cell. A through-poses start can be a route node.
    reason = {
        through.START_OCCUPIED: "分段起点检查失败，可能涉及引导点占用或同格朝向冲突",
        through.GOAL_OCCUPIED: "分段目标被占用，可能是路网引导点或最终目标",
        through.START_OUTSIDE_MAP: "分段起点超出规划地图",
        through.GOAL_OUTSIDE_MAP: "分段目标超出规划地图",
        through.TIMEOUT: "分段规划超时",
        through.NO_VALID_PATH: "分段规划未找到可通行路径",
        through.NO_VIAPOINTS_GIVEN: "分段规划未收到目标点",
        through.TF_ERROR: "分段规划坐标变换失败",
        plan.START_OCCUPIED: "起点检查失败，可能涉及起点占用或同格朝向冲突",
        plan.GOAL_OCCUPIED: "目标被占用，规划器未找到可接受的目标位姿",
        plan.NO_VALID_PATH: "规划器未找到可通行路径",
        plan.START_OUTSIDE_MAP: "起点超出规划地图",
        plan.GOAL_OUTSIDE_MAP: "目标超出规划地图",
        plan.TIMEOUT: "规划超时",
        plan.TF_ERROR: "规划坐标变换失败",
    }.get(result.error_code, result.error_msg)
    return f"{message}（状态 {response.status}，错误 {result.error_code}）{reason}"


def compute(client, request, message):
    handle = yield from wait_for(client.send_goal_async(request))
    if not handle.accepted:
        raise ValueError(message)
    response = yield from wait_for(handle.get_result_async())
    if response.status != 4 or response.result.error_code:
        raise ValueError(action_failure(response, message))
    return response.result


def survey_junctions(graph):
    """Represent an existing survey revisit as one junction in the trial graph.

    No new proximity search or links. Keep the first recorded position and
    never change the saved graph, the task poses or the raw survey.
    """
    nodes = {f["properties"]["id"]: f for f in graph["features"] if f["geometry"]["type"] == "Point"}
    roads = [f for f in graph["features"] if f["geometry"]["type"] == "MultiLineString"]
    parent = {i: i for i in nodes}

    def root(i):
        while parent[i] != i:
            i = parent[i]
        return i

    for road in roads:
        props = road["properties"]
        if props.get("revisit"):
            a, b = root(props["startid"]), root(props["endid"])
            parent[max(a, b)] = min(a, b)
    features = [point for i, point in nodes.items() if root(i) == i]
    count = len(features)
    seen = set()
    for road in roads:
        props = road["properties"]
        a, b = root(props["startid"]), root(props["endid"])
        if a == b or (a, b) in seen:
            continue
        seen.add((a, b))
        xy = [nodes[i]["geometry"]["coordinates"] for i in (a, b)]
        features.append(dict(road, properties=dict(props, startid=a, endid=b),
                             geometry=dict(road["geometry"], coordinates=[xy])))
    return dict(graph, nodes=count, roads=len(seen)//2, features=features)


class Navigator:
    def __init__(self, node):
        self.node = node
        self.active = False
        node.create_subscription(NavigateToPose.Impl.FeedbackMessage, "/navigate_to_pose/_action/feedback",
                                 self.feedback, 10)
        self.visualizer = AsyncParameterClient(node, "controller_server")
        self.visualizing = False
        node.create_subscription(MarkerArray, "/controller_server/candidate_trajectories",
                                 self.candidates, 1)
        self.network = None
        path = node.work / "active-network.geojson"
        use_network = os.getenv("AS2_NAV_ROUTE") == "1" or (
            os.getenv("AS2_UNITREE_WEB") == "1" and
            any(os.getenv(k) == "1" for k in ("AS2_SIM_ROUTE_FIRST", "AS2_SIM_SCAN_REFERENCE")))
        graph = json.loads(path.read_bytes()) if experimental() and use_network and path.is_file() else None
        if graph and graph.get("map") == node.map_id:
            from .sim_terrain import adapter
            if adapter() and graph.get("source") == "survey" and graph.get("revisits"):
                path = node.work / "survey-junctions.geojson"
                path.write_text(json.dumps(survey_junctions(graph)))
            self.network = path
        if self.network:
            node.create_subscription(ComputeAndTrackRoute.Impl.FeedbackMessage,
                                     "/compute_and_track_route/_action/feedback", self.route_feedback, 10)
            self.route = ActionClient(node, ComputeRoute, "/compute_route")
        self.through = ActionClient(node, ComputePathThroughPoses, "/compute_path_through_poses")
        self.single = ActionClient(node, NavigateToPose, "/navigate_to_pose")
        node.create_subscription(Bool, "/lifecycle_manager/managed_nodes_activated", self.activation,
                                 QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
        node.create_subscription(Trajectory, "/controller_server/optimal_trajectory", self.trajectory, 5)

    def route_feedback(self, msg):
        if self.node.phase not in ("starting", "running"):
            return
        data = msg.feedback
        # RouteTracker 1.5.2 sets rerouted on its initial feedback as well.
        # Report only a changed route within the same tracking action.
        action_id = bytes(msg.goal_id.uuid)
        ids = [v.nodeid for v in data.route.nodes]
        if getattr(self, "_tracking_action", None) != action_id:
            self._tracking_action = action_id
            self.node.route_rerouted = False
        elif data.rerouted and ids and ids != self.node.route_ids:
            self.node.route_rerouted = True
        self.node.route_ids = ids
        self.node.route_edge = data.current_edge_id

    def feedback(self, msg):
        if self.node.phase in ("starting", "running") and self.node.evaluation:
            self.node.evaluation.feedback(bytes(msg.goal_id.uuid), msg.feedback.number_of_recoveries)

    def show_candidates(self, enabled):
        # Optional diagnostics must never gate startup or motion.
        if self.visualizing != enabled and self.visualizer.services_are_ready():
            self.visualizing = enabled
            request = self.visualizer.set_parameters_atomically([
                Parameter("FollowPath.visualize", value=enabled)])
            request.add_done_callback(self.visualization_result)

    def visualization_result(self, future):
        if future.exception() or not future.result().result.successful:
            self.visualizing = False
            self.node.get_logger().warn("MPPI candidate visualization unavailable")

    def candidates(self, msg):
        if self.visualizing and self.node.phase == "running":
            self.node.candidates = [
                [[round(p.x, 3), round(p.y, 3)] for p in marker.points]
                for marker in msg.markers if marker.header.frame_id == "odom"
                and marker.type == Marker.LINE_STRIP and marker.action == Marker.ADD]

    def activation(self, msg):
        self.active = msg.data

    def trajectory(self, msg):
        if self.node.phase == "running" and msg.header.frame_id == "odom":
            self.node.local_xy = [[p.pose.position.x, p.pose.position.y] for p in msg.points]

    def ready(self):
        return self.active and self.single.server_is_ready() and (
            not self.network or self.route.server_is_ready())

    def resolve_headings(self):
        node = self.node
        start = node.position()
        points = node.waypoints or [node.goal]
        for i in range(node.completed, len(points)):
            point = points[i]
            if node.auto_yaw and node.auto_yaw[i]:
                request = ComputePathToPose.Goal(planner_id="FreeHeading", start=pose(start),
                                                 use_start=True, goal=pose(point))
                result = yield from compute(node.planner, request, f"第 {i+1} 站不可达，请调整巡检点")
                xy = [(p.pose.position.x, p.pose.position.y) for p in result.path.poses]
                if not xy:
                    raise ValueError(f"第 {i+1} 站没有完整路径")
                q = result.path.poses[-1].pose.orientation
                point[2] = 2 * math.atan2(q.z, q.w)
                if not node.waypoints and not self.network:
                    yield result.path, [list(p) for p in xy]
            start = point

    def reference(self):
        node = self.node
        result = yield from compute(self.route, ComputeRoute.Goal(
            start=pose(node.position()), goal=pose(node.goal), use_start=True, use_poses=True),
            "路网不连通，请检查引导路线")
        node.route_ids = [p.nodeid for p in result.route.nodes]
        xy = [[p.pose.position.x, p.pose.position.y] for p in result.path.poses]
        if not xy or result.path.header.frame_id != "map":
            raise ValueError("没有有效的地图参考路径")
        if xy[-1] != list(node.goal[:2]):
            xy.append(list(node.goal[:2]))
        yield result.path, xy

    def preview(self):
        node = self.node
        yield from self.resolve_headings()
        stations = self.stations()[node.completed:]
        if self.network:
            start = pose(node.position())
            ids = []
            for target in stations:
                route = yield from compute(self.route, ComputeRoute.Goal(
                    start=start, goal=target, use_start=True, use_poses=True), "路网不连通，请检查引导路线")
                ids.extend(p.nodeid for p in route.route.nodes)
                start = target
            node.route_ids = ids
        # Preview checks the requested stops. Navigation replans through the graph in the BT.
        request = ComputePathThroughPoses.Goal(planner_id="GridBased")
        request.goals.header.frame_id = "map"
        request.goals.goals = stations
        result = yield from compute(self.through, request, "巡检路径不通，请调整站点")
        path = result.path
        xy = [[p.pose.position.x, p.pose.position.y] for p in path.poses]
        if (result.last_reached_index != result.ALL_GOALS or path.header.frame_id != "map"
                or not xy):
            raise ValueError("巡检路径不完整，请调整站点")
        yield path, xy

    def stations(self):
        return [pose(point) for point in (self.node.waypoints or [self.node.goal])]

    def execute(self):
        node = self.node
        free = node.auto_yaw and node.auto_yaw[node.completed]
        onboard = not experimental()
        point = [*node.goal[:2], node.position()[2]] if onboard and free else node.goal
        request = NavigateToPose.Goal(pose=pose(point))
        if onboard:
            request.pose.header.stamp = node.stamp
        if free:
            from .runtime import free_heading_tree
            request.behavior_tree = free_heading_tree(node.work, self.network)
        return self.single.send_goal_async(request)
