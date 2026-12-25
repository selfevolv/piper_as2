// ROS 2 Lyrical FollowPath adapter for the upstream Foxy SCAN pair.
// Only controller_server owns the Nav2 velocity output.
#include <nav2_core/controller.hpp>
#include <nav2_core/controller_exceptions.hpp>
#include <nav2_ros_common/node_utils.hpp>
#include <nav2_costmap_2d/costmap_2d_ros.hpp>
#include <nav2_regulated_pure_pursuit_controller/regulated_pure_pursuit_controller.hpp>
#include <pluginlib/class_list_macros.hpp>
#include <algorithm>
#include <atomic>
#include <cmath>
#include <mutex>
#include <string>

namespace as2 {
using Map = nav2_costmap_2d::Costmap2DROS;
using Path = nav_msgs::msg::Path;
using Pose = geometry_msgs::msg::PoseStamped;
using Cmd = geometry_msgs::msg::TwistStamped;
using Header = std_msgs::msg::Header;
static double angle(const geometry_msgs::msg::Quaternion &q) {
  return std::atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z));
}
// Reuse Nav2's in-place rotation and footprint projection without invoking
// its path follower. Only SCAN may command translation.
class ScanRotation final
    : public nav2_regulated_pure_pursuit_controller::RegulatedPurePursuitController {
  // Caller holds the RPP parameter lock. Pure rotation has no carrot distance.
  void checkRotation(const Pose &pose, double yaw_rate) {
    std::unique_lock<nav2_costmap_2d::Costmap2D::mutex_t> map_lock(*costmap_->getMutex());
    if (collision_checker_->isCollisionImminent(pose, 0., yaw_rate, 0., 0.))
      throw nav2_core::NoValidControl("SCAN: predicted collision during in-place rotation");
  }

public:
  void checkTracking(const Pose &pose, const geometry_msgs::msg::Twist &v) {
    // RPP cannot project lateral motion. Leave all translation to SCAN.
    if (v.linear.x != 0. || v.linear.y != 0. || v.angular.z == 0.)
      return;
    std::lock_guard<std::mutex> params_lock(param_handler_->getMutex());
    checkRotation(pose, v.angular.z);
  }

  void rotate(const Pose &pose, const Pose &goal, const geometry_msgs::msg::Twist &speed,
              Cmd &result) {
    std::lock_guard<std::mutex> params_lock(param_handler_->getMutex());
    const double delta = angle(goal.pose.orientation) - angle(pose.pose.orientation);
    if (!std::isfinite(delta))
      throw nav2_core::NoValidControl("SCAN: invalid goal heading");
    auto &v = result.twist;
    rotateToHeading(v.linear.x, v.angular.z, std::atan2(std::sin(delta), std::cos(delta)), speed);
    checkRotation(pose, v.angular.z);
  }
};

class ScanController final : public nav2_core::Controller {
  ScanRotation rotation_;
  std::shared_ptr<Map> map_;
  nav2::TransformBuffer::SharedPtr tf_;
  rclcpp::Clock::SharedPtr clock_;
  nav2::Publisher<Path>::SharedPtr path_;
  nav2::Subscription<Cmd>::SharedPtr output_;
  nav2::Subscription<Header>::SharedPtr fused_;
  struct Inbox {
    std::mutex mutex;
    Header cloud;
    Cmd cmd;
    int64_t received = 0;
  };
  std::shared_ptr<Inbox> inbox_;
  Path guide_;
  std::string route_;
  geometry_msgs::msg::Point sent_goal_;
  double max_speed_{};
  std::atomic<double> limit_{0.0};
  double tolerance_{};
  static void require(bool ok, const char *reason) {
    if (!ok)
      throw nav2_core::NoValidControl(reason);
  }

public:
  void configure(const nav2::LifecycleNode::WeakPtr &parent, std::string name,
                 nav2::TransformBuffer::SharedPtr tf, std::shared_ptr<Map> map) override {
    auto node = parent.lock();
    map_ = map;
    tf_ = tf;
    clock_ = node->get_clock();
    max_speed_ = nav2::declare_or_get_parameter<double>(node, name + ".max_speed");
    require(std::isfinite(max_speed_) && max_speed_ > 0, "SCAN: invalid tracker speed");
    limit_ = max_speed_;
    tolerance_ = map_->get_parameter("transform_tolerance").as_double();
    rotation_.configure(parent, name + ".goal_rotation", tf, map);
    auto box = inbox_ = std::make_shared<Inbox>();
    path_ = node->create_publisher<Path>("/as2_scan/initial_path", rclcpp::QoS(1));
    output_ = node->create_subscription<Cmd>(
        "/as2_scan/tracking",
        [box, clock = clock_](Cmd::ConstSharedPtr msg) {
          std::lock_guard<std::mutex> lock(box->mutex);
          box->cmd = *msg;
          box->received = clock->now().nanoseconds();
        },
        rclcpp::QoS(1));
    fused_ = node->create_subscription<Header>(
        "/as2_scan/fused",
        [box](Header::ConstSharedPtr msg) {
          std::lock_guard<std::mutex> lock(box->mutex);
          box->cloud = *msg;
        },
        rclcpp::QoS(1));
  }
  void cleanup() override {
    reset();
    rotation_.cleanup();
    output_.reset();
    fused_.reset();
    path_.reset();
    inbox_.reset();
    map_.reset();
    tf_.reset();
  }
  void activate() override {
    reset();
    rotation_.activate();
    path_->on_activate();
  }
  void deactivate() override {
    rotation_.deactivate();
    path_->on_deactivate();
    reset();
  }
  void reset() override {
    rotation_.reset();
    guide_ = Path{};
    route_.clear();
  }
  void newPathReceived(const Path &p) override {
    guide_ = p;
    route_.clear();
  }
  void setSpeedLimit(const double &value, const bool &percentage) override {
    limit_ = value == 0 ? max_speed_ :
        std::clamp(percentage ? max_speed_ * value / 100. : value, 0., max_speed_);
  }
  Cmd computeVelocityCommands(const Pose &pose, const geometry_msgs::msg::Twist &speed,
                              nav2_core::GoalChecker *checker, const Path &local,
                              const Pose &goal) override {
    Cmd result;
    auto now = clock_->now();
    result.header.frame_id = map_->getBaseFrameID();
    result.header.stamp = now;
    require(!guide_.poses.empty() && pose.header.frame_id == "odom", "SCAN: missing route or odom");
    Cmd command;
    Header cloud;
    int64_t rx;
    {
      std::lock_guard<std::mutex> lock(inbox_->mutex);
      command = inbox_->cmd;
      cloud = inbox_->cloud;
      rx = inbox_->received;
    }
    auto fresh = [&](int64_t ns) {
      auto dt = (now.nanoseconds() - ns) * 1e-9;
      return ns > 0 && dt >= 0 && dt <= tolerance_;
    };
    const auto fused_ns = rclcpp::Time(cloud.stamp).nanoseconds();
    if (!fresh(fused_ns)) {
      require(fused_ns > 0, "SCAN: waiting for first fused lidar stamp");
      const double age = (now.nanoseconds() - fused_ns) * 1e-9;
      throw nav2_core::NoValidControl(
          std::string(age < 0 ? "SCAN: future fused lidar" : "SCAN: stale fused lidar") +
          " age=" + std::to_string(age) + "s tolerance=" + std::to_string(tolerance_) + "s");
    }
    require(path_->get_subscription_count() > 0 && output_->get_publisher_count() == 1 &&
                fused_->get_publisher_count() == 1,
            "SCAN: missing or ambiguous endpoint");
    double a = 0, x = 0, y = 0;
    if (guide_.header.frame_id != "odom") {
      try {
        auto t = tf_->lookupTransform("odom", guide_.header.frame_id, tf2::TimePointZero);
        require(fresh(rclcpp::Time(t.header.stamp).nanoseconds()), "SCAN: stale map transform");
        a = angle(t.transform.rotation);
        x = t.transform.translation.x;
        y = t.transform.translation.y;
      } catch (const tf2::TransformException &) {
        throw nav2_core::ControllerTFError("SCAN map to odom unavailable");
      }
    }
    // controller_server supplies the full goal in the local costmap frame.
    // A zero twist alone can also mean an emergency stop or missing spline.
    const bool finished = !route_.empty() && command.header.frame_id == route_ + "/finished";
    if (!route_.empty()) {
      if (!finished && command.header.frame_id != route_)
        return result;
      require(fresh(rx) && fresh(rclcpp::Time(command.header.stamp).nanoseconds()),
              "SCAN: stale tracker or odometry");
    }
    require(checker && goal.header.frame_id == pose.header.frame_id, "SCAN: invalid goal frame");
    // A tracker stop without a completion marker can be an emergency stop.
    if (!route_.empty() && !finished && command.twist.linear.x == 0. &&
        command.twist.linear.y == 0. && command.twist.angular.z == 0.)
      return result;
    if (checker->isGoalXYReached(pose.pose, goal.pose, speed, local)) {
      if (!checker->isGoalReached(pose.pose, goal.pose, speed, local))
        rotation_.rotate(pose, goal, speed, result);
      return result;
    }
    auto distance = [](const auto &p, const auto &q) { return std::hypot(p.x-q.x, p.y-q.y); };
    bool refresh = route_.empty() || finished;
    if (!refresh) {
      geometry_msgs::msg::Pose tolerance;
      geometry_msgs::msg::Twist velocity;
      double length;
      require(checker->getTolerances(tolerance, velocity, length), "SCAN: missing goal tolerance");
      refresh = distance(sent_goal_, goal.pose.position) > tolerance.position.x;
    }
    if (refresh) {
      Path ref;
      ref.header.frame_id = "odom";
      ref.header.stamp = now;
      auto transform = [&](const Pose &v) {
        auto &p = v.pose.position;
        Pose q;
        q.header = ref.header;
        q.pose.position.x = x + cos(a) * p.x - sin(a) * p.y;
        q.pose.position.y = y + sin(a) * p.x + cos(a) * p.y;
        const double yaw = a + angle(v.pose.orientation);
        q.pose.orientation.z = std::sin(yaw / 2);
        q.pose.orientation.w = std::cos(yaw / 2);
        return q;
      };
      auto first = guide_.poses.begin();
      if (!route_.empty()) {
        // Nav2 prunes the start of the route and clips its far end to the local map.
        // Match its first point but keep the entire untravelled suffix.
        require(!local.poses.empty() && local.header.frame_id == "odom", "SCAN: missing remaining path");
        const auto &anchor = local.poses.front().pose.position;
        first = std::min_element(first, guide_.poses.end(), [&](const Pose &u, const Pose &v) {
          return distance(transform(u).pose.position, anchor) < distance(transform(v).pose.position, anchor);
        });
      }
      for (auto it = first; it != guide_.poses.end(); ++it) {
        auto q = transform(*it);
        if (it + 1 == guide_.poses.end()) {
          q.pose = goal.pose;
          q.pose.position.z = 0.;
        }
        const auto &last = ref.poses.empty() ? pose.pose.position : ref.poses.back().pose.position;
        if (distance(q.pose.position, last) > 1e-6)
          ref.poses.push_back(q);
      }
      require(!ref.poses.empty(), "SCAN: no segment");
      sent_goal_ = goal.pose.position;
      route_ = "scan_route_" + std::to_string(now.nanoseconds());
      path_->publish(ref);
      return result;
    }
    auto &v = command.twist;
    require(std::isfinite(v.linear.x) && std::isfinite(v.linear.y) && std::isfinite(v.angular.z),
            "SCAN: invalid command");
    double scale = std::min(1., limit_.load() / std::max(1e-9, std::hypot(v.linear.x, v.linear.y)));
    v.linear.x *= scale;
    v.linear.y *= scale;
    rotation_.checkTracking(pose, v);
    result.twist = v;
    return result;
  }
};
} // namespace as2
PLUGINLIB_EXPORT_CLASS(as2::ScanController, nav2_core::Controller)
