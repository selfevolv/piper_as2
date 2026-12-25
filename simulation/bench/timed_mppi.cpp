// Optional Nav2 Lyrical simulation plugin. No commands or parameters are changed.
#include <chrono>
#include <cstdio>
#include <memory>
#include <string>
#include "nav2_core/controller.hpp"
#include "pluginlib/class_list_macros.hpp"
#include "pluginlib/class_loader.hpp"

namespace as2_sim {
class TimedMPPI final : public nav2_core::Controller {
  pluginlib::ClassLoader<nav2_core::Controller> loader_{"nav2_core", "nav2_core::Controller"};
  nav2_core::Controller::Ptr controller_ =
    loader_.createSharedInstance("nav2_mppi_controller::MPPIController");

public:
  void configure(const nav2::LifecycleNode::WeakPtr & parent, std::string name,
                 nav2::TransformBuffer::SharedPtr tf,
                 std::shared_ptr<nav2_costmap_2d::Costmap2DROS> costmap) override {
    controller_->configure(parent, name, tf, costmap);
  }
  void cleanup() override { controller_->cleanup(); }
  void activate() override { controller_->activate(); }
  void deactivate() override { controller_->deactivate(); }
  bool cancel() override { return controller_->cancel(); }
  void reset() override { controller_->reset(); }
  void newPathReceived(const nav_msgs::msg::Path & path) override {
    controller_->newPathReceived(path);
  }
  void setSpeedLimit(const double & limit, const bool & percentage) override {
    controller_->setSpeedLimit(limit, percentage);
  }
  geometry_msgs::msg::TwistStamped computeVelocityCommands(
      const geometry_msgs::msg::PoseStamped & pose, const geometry_msgs::msg::Twist & velocity,
      nav2_core::GoalChecker * checker, const nav_msgs::msg::Path & path,
      const geometry_msgs::msg::PoseStamped & goal) override {
    using Clock = std::chrono::steady_clock;
    const auto start = Clock::now();
    auto cmd = controller_->computeVelocityCommands(pose, velocity, checker, path, goal);
    const auto ns = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start);
    std::fprintf(stderr, "AS2_MPPI_NS %lld\n", static_cast<long long>(ns.count()));
    return cmd;
  }
};
}  // namespace as2_sim
PLUGINLIB_EXPORT_CLASS(as2_sim::TimedMPPI, nav2_core::Controller)
