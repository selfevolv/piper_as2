"""Adapt SCAN's ROS 2 I/O, reference tracking and emergency stops for Nav2."""
from pathlib import Path


def edit(name, *changes):
    p = Path('src/planner') / name
    text = p.read_text()
    for old, new, count in changes:
        if text.count(old) != count:
            raise ValueError(f'Unexpected SCAN source in {p}: {old}')
        text = text.replace(old, new)
    p.write_text(text)


# Fuse a complete acquisition in the same executor callback. Depth images
# still use SCAN's periodic update. Never acknowledge a rejected cloud.
grid = Path('src/planner/plan_env/src/grid_map.cpp').read_text()
# Foxy message_filters accepts rmw_qos_profile_t. Lyrical accepts rclcpp::QoS.
sensor_qos = 'qos.get_rmw_qos_profile()' if 'rmw_qos_profile_sensor_data' in grid else 'qos'
edit('plan_env/include/plan_env/grid_map.h',
     ('#include <cmath>', '#include <cmath>\n#include <future>\n#include <std_msgs/msg/header.hpp>', 1),
     ('  rclcpp::Subscription<nav_msgs::msg::Odometry>::SharedPtr lidar_pose_sub_;\n', '', 1),
     ('  rclcpp::Subscription<sensor_msgs::msg::PointCloud2>::SharedPtr cloud_sub_;',
      '''  using Lidar = sensor_msgs::msg::PointCloud2;
  using Pose = nav_msgs::msg::Odometry;
  message_filters::Subscriber<Lidar> cloud_sub_;
  message_filters::Subscriber<Pose> lidar_pose_sub_;
  using ExactLidar = message_filters::sync_policies::ExactTime<Lidar, Pose>;
  using LidarSync = message_filters::Synchronizer<ExactLidar>;
  std::shared_ptr<LidarSync> lidar_sync_;
  void pairLidar(Lidar::ConstSharedPtr points, Pose::ConstSharedPtr pose) {
    md_.has_ray_pose_ = false;
    sensorPoseCallback(pose);
    if (!md_.has_ray_pose_) return;
    cloudCallback(points);
    if (!md_.occ_need_update_ || !md_.use_cloud_update_) return;
    updateOccupancyCallback();
    fused_cloud_ = points->header.stamp;
    fused_pub_->publish(points->header);
  }
  rclcpp::Publisher<std_msgs::msg::Header>::SharedPtr fused_pub_;''', 1),
     ('  inline double getResolution();', '''  inline double getResolution();
  int displayProbe(const Eigen::Vector3d &p) {
    return getInflateOccupancyFromBuffer(p, md_.occupancy_buffer_inflate_);
  }
  builtin_interfaces::msg::Time fused_cloud_;''', 1))
edit('plan_env/src/grid_map.cpp',
     ('''    lidar_pose_sub_ = node_->create_subscription<nav_msgs::msg::Odometry>(
        "sensor_pose", rclcpp::SensorDataQoS(),
        std::bind(&GridMap::sensorPoseCallback, this, std::placeholders::_1));
    cloud_sub_ = node_->create_subscription<sensor_msgs::msg::PointCloud2>(
        "cloud", rclcpp::SensorDataQoS(),
        std::bind(&GridMap::cloudCallback, this, std::placeholders::_1));''',
      f'''    auto qos = rclcpp::SensorDataQoS().keep_last(1);
    lidar_pose_sub_.subscribe(node_, "sensor_pose", {sensor_qos});
    cloud_sub_.subscribe(node_, "cloud", {sensor_qos});
    lidar_sync_ = std::make_shared<LidarSync>(
        ExactLidar(rmw_qos_profile_sensor_data.depth), cloud_sub_, lidar_pose_sub_);
    lidar_sync_->registerCallback(std::bind(&GridMap::pairLidar, this, std::placeholders::_1, std::placeholders::_2));
    fused_pub_ = node_->create_publisher<std_msgs::msg::Header>("fused", 1);''', 1),
     ('  occ_timer_ = node_->create_wall_timer(',
      '''  if (mp_.sensor_type_ != "lidar")
    occ_timer_ = node_->create_wall_timer(''', 1))
edit('plan_manage/include/plan_manage/scan_replan_fsm.h',
     ('  private:', '''  private:
    int64_t blocked_cloud_{-1};
    bool shortened_{false};
    Eigen::Vector3d reference_goal_;
    rclcpp::Publisher<nav_msgs::msg::Path>::SharedPtr trace_pub_;
    rclcpp::Publisher<sensor_msgs::msg::PointCloud>::SharedPtr cylinders_pub_;
    builtin_interfaces::msg::Time body_stamp_;
    int64_t route_id_{0};''', 1))
edit('plan_manage/src/scan_replan_fsm.cpp',
     ('    bspline_pub_ =', '''    trace_pub_ = node_->create_publisher<nav_msgs::msg::Path>("spline", 1);
    cylinders_pub_ = node_->create_publisher<sensor_msgs::msg::PointCloud>("cylinders", rclcpp::SensorDataQoS());
    bspline_pub_ =''', 1),
     ('    odom_pos_(0) = msg->pose.pose.position.x;', '''    body_stamp_ = msg->header.stamp;
    odom_pos_(0) = msg->pose.pose.position.x;''', 1),
     ('    bool success = planGlobalTrajByWaypoints(waypoints);',
      '''    blocked_cloud_ = -1;
    shortened_ = false;
    reference_goal_ = waypoints.back();
    bool success = planGlobalTrajByWaypoints(waypoints);
    route_id_ = success ? rclcpp::Time(msg->header.stamp).nanoseconds() : 0;''', 1),
     ('      visualization_->displayOptimalTraj(info->position_traj_, 0);', '''
      // Marker fields differ between Foxy and Lyrical. Use the same samples in a Path.
      nav_msgs::msg::Path trace;
      trace.header.frame_id = "odom";
      trace.header.stamp = node_->now();
      const double duration = info->position_traj_.getTimeSum();
      const int count = std::max(1, static_cast<int>(std::ceil(duration / 0.1)));
      for (int i=0; i<=count; ++i) {
        auto pt = info->position_traj_.evaluateDeBoorT(duration * i / count);
        geometry_msgs::msg::PoseStamped p;
        p.header = trace.header;
        p.pose.position.x = pt(0);
        p.pose.position.y = pt(1);
        p.pose.position.z = pt(2);
        p.pose.orientation.w = 1.;
        trace.poses.push_back(p);
      }
      trace_pub_->publish(trace);
      visualization_->displayOptimalTraj(info->position_traj_, 0);''', 1),
     ('bspline.traj_id = info->traj_id_;', 'bspline.traj_id = route_id_;', 2),
     ('    auto map = planner_manager_->grid_map_;\n\n    if (exec_state_ == WAIT_TARGET',
      '''    auto map = planner_manager_->grid_map_;
    if (have_odom_ && cylinders_pub_->get_subscription_count() && rclcpp::Time(map->fused_cloud_).nanoseconds() > 0) {
      // Match the upstream self_inflation marker, but query the native buffer
      // at odom Z. Testing the whole marker against inflated voxels doubles inflation.
      sensor_msgs::msg::PointCloud model;
      model.header.frame_id = "odom";
      model.header.stamp = std::min(rclcpp::Time(map->fused_cloud_), rclcpp::Time(body_stamp_));
      const auto yaw = getOdomYaw();
      Eigen::Vector3d heading(std::cos(yaw), std::sin(yaw), 0.);
      model.channels.resize(4);
      model.channels[0].name = "hit";
      model.channels[1].name = "radius";
      model.channels[2].name = "up";
      model.channels[3].name = "down";
      for (double sign : {1., -1.}) {
        const Eigen::Vector3d center = odom_pos_ + sign * self_double_cylinder_offset_ * heading;
        geometry_msgs::msg::Point32 point;
        point.x = center.x(); point.y = center.y(); point.z = center.z();
        model.points.push_back(point);
        model.channels[0].values.push_back(map->displayProbe(center));
        model.channels[1].values.push_back(self_double_cylinder_radius_);
        model.channels[2].values.push_back(self_inflation_z_up_);
        model.channels[3].values.push_back(self_inflation_z_down_);
      }
      cylinders_pub_->publish(model);
    }

    if (exec_state_ == WAIT_TARGET''', 1))
edit('plan_manage/src/closed_loop_controller.cpp',
     ('#include <geometry_msgs/msg/twist.hpp>', '''#include <geometry_msgs/msg/twist.hpp>
#include <geometry_msgs/msg/twist_stamped.hpp>''', 1),
     ('create_publisher<geometry_msgs::msg::Twist>("cmd_vel", 20)',
      'create_publisher<geometry_msgs::msg::TwistStamped>("tracking", 1)', 1),
     ('    odom_yaw_ =', '    source_stamp_ = msg->header.stamp;\n    odom_yaw_ =', 1),
     ('cmd_vel_pub_->publish(cmd);', 'output(cmd);', 1),
     ('''    if (exec_time_ >= traj_duration_ && pos_error.norm() < finish_dist_)
      command = geometry_msgs::msg::Twist();
    cmd_vel_pub_->publish(command);''',
      '''    const bool finished = exec_time_ >= traj_duration_ && pos_error.norm() < finish_dist_;
    if (finished)
      command = geometry_msgs::msg::Twist();
    output(command, finished);''', 1),
     ('rclcpp::Publisher<geometry_msgs::msg::Twist>::SharedPtr cmd_vel_pub_;',
      '''void output(const geometry_msgs::msg::Twist &cmd, bool finished = false) {
    geometry_msgs::msg::TwistStamped reply;
    reply.header.stamp = source_stamp_;
    reply.header.frame_id = "scan_route_" + std::to_string(traj_id_);
    if (finished) reply.header.frame_id += "/finished";
    reply.twist = cmd;
    cmd_vel_pub_->publish(reply);
  }
  builtin_interfaces::msg::Time source_stamp_;
  rclcpp::Publisher<geometry_msgs::msg::TwistStamped>::SharedPtr cmd_vel_pub_;''', 1))

# A Nav2 reference is a path, not a replacement goal. Keep SCAN's own
# target selection, including its occupancy adjustment and progress cursor.
edit('plan_manage/src/scan_replan_fsm.cpp',
     ('    if (!planner_manager_->planGlobalTraj(\n            start_pt_,',
      '''    if (navi_mode_ != NAVI_MODE::REFERENCE_PATH && !planner_manager_->planGlobalTraj(
            start_pt_,''', 1),
     ('    if (t > planner_manager_->global_data_.global_duration_) // Last global point\n    {',
      '''    if (t >= planner_manager_->global_data_.global_duration_) // Last global point
    {
      if (navi_mode_ == NAVI_MODE::REFERENCE_PATH)
        planner_manager_->global_data_.last_progress_time_ =
            std::max(planner_manager_->global_data_.last_progress_time_, dist_min_t);''', 1),
     ('    if ((end_pt_ - local_target_pt_).norm() <',
      '''    if (navi_mode_ == NAVI_MODE::REFERENCE_PATH)
      planner_manager_->reference_end_ = target_t;
    if ((end_pt_ - local_target_pt_).norm() <''', 1))

# Keep the original polynomial intact. A shortened endpoint belongs only to
# the current observation, including retries and the end of a temporary spline.
edit('plan_manage/src/scan_replan_fsm.cpp',
     ('    const double duration = global_data.global_duration_;', '''    if (navi_mode_ == NAVI_MODE::REFERENCE_PATH) {
      global_data.global_duration_ = global_data.global_traj_.getTimeSum();
      // Preserve the exact endpoint at the Nav2 tolerance boundary.
      end_pt_ = reference_goal_;
      shortened_ = false;
    }
    const double duration = global_data.global_duration_;''', 1),
     ('        global_data.global_duration_ = t;', '''        global_data.global_duration_ = t;
        shortened_ = navi_mode_ == NAVI_MODE::REFERENCE_PATH;''', 1),
     ('    if (!adjustGlobalTargetIfOccupied())',
      '    if (navi_mode_ != NAVI_MODE::REFERENCE_PATH && !adjustGlobalTargetIfOccupied())', 3),
     ('    switch (exec_state_)', '''    if ((exec_state_ == GEN_NEW_TRAJ || exec_state_ == REPLAN_TRAJ) &&
        blocked_cloud_ == rclcpp::Time(planner_manager_->grid_map_->fused_cloud_).nanoseconds())
      return;
    switch (exec_state_)''', 1),
     ('    getLocalTarget();', '''    if (navi_mode_ == NAVI_MODE::REFERENCE_PATH) {
      const auto stamp = rclcpp::Time(planner_manager_->grid_map_->fused_cloud_).nanoseconds();
      if (stamp == blocked_cloud_) return false;
      if (!adjustGlobalTargetIfOccupied()) {
        blocked_cloud_ = stamp;
        return false;
      }
    }
    getLocalTarget();
    if (navi_mode_ == NAVI_MODE::REFERENCE_PATH &&
        planner_manager_->reference_end_ < planner_manager_->global_data_.global_duration_)
      shortened_ = true;
    if (navi_mode_ == NAVI_MODE::REFERENCE_PATH && planner_manager_->tooClose(start_pt_, local_target_pt_)) {
      blocked_cloud_ = rclcpp::Time(planner_manager_->grid_map_->fused_cloud_).nanoseconds();
      return false;
    }''', 1),
     ('      if (t_cur > info->duration_ - 1e-2)\n      {', '''      if (t_cur > info->duration_ - 1e-2)
      {
        if (shortened_) {
          changeFSMExecState(GEN_NEW_TRAJ, "FSM");
          return;
        }''', 1))

edit('plan_manage/include/plan_manage/planner_manager.h',
     ('    bool reboundReplan(', '''    bool tooClose(const Eigen::Vector3d &start, const Eigen::Vector3d &target) const {
      return (start - target).head<2>().norm() < finish_dist_;
    }
    bool reboundReplan(''', 1))
edit('plan_manage/src/planner_manager.cpp',
     ('    pp_.max_vel_ = get_double', '''    finish_dist_ = get_double("manager.finish_dist", 0.15);
    pp_.max_vel_ = get_double''', 1),
     ('if ((start_pt - local_target_pt).norm() < 0.2)', 'if (tooClose(start_pt, local_target_pt))', 1))

# Even a route shorter than the horizon must seed the spline with its bends.
# Fit the existing polynomial to the boundary *errors* against the guide.
# The randomized retry keeps its original displacement about this same guide.
edit('plan_manage/include/plan_manage/planner_manager.h',
     ('    GlobalTrajData global_data_;', '''    GlobalTrajData global_data_;
    double reference_end_ = -1.;
    double finish_dist_;''', 1))
edit('plan_manage/src/planner_manager.cpp',
     ('        if (!flag_randomPolyTraj)', '''        const double begin = reference_end_ < 0 ? 0 : global_data_.last_progress_time_;
        const bool guided = reference_end_ > begin;
        Eigen::Vector3d p0 = start_pt, v0 = start_vel, a0 = start_acc;
        Eigen::Vector3d p1 = local_target_pt, v1 = local_target_vel, a1 = Eigen::Vector3d::Zero();
        if (guided)
        {
          time = reference_end_ - begin;
          p0 -= global_data_.getPosition(begin);
          v0 -= global_data_.getVelocity(begin);
          a0 -= global_data_.getAcceleration(begin);
          p1 -= global_data_.getPosition(reference_end_);
          v1 -= global_data_.getVelocity(reference_end_);
          a1 -= global_data_.getAcceleration(reference_end_);
        }

        if (!flag_randomPolyTraj)''', 1),
     ('one_segment_traj_gen(start_pt, start_vel, start_acc, local_target_pt, local_target_vel, Eigen::Vector3d::Zero(), time)',
      'one_segment_traj_gen(p0, v0, a0, p1, v1, a1, time)', 1),
     ('random_inserted_pt = (start_pt + local_target_pt) / 2', 'random_inserted_pt = (p0 + p1) / 2', 1),
     ('pos.col(0) = start_pt;', 'pos.col(0) = p0;', 1),
     ('pos.col(2) = local_target_pt;', 'pos.col(2) = p1;', 1),
     ('minSnapTraj(pos, start_vel, local_target_vel, start_acc, Eigen::Vector3d::Zero(), t)',
      'minSnapTraj(pos, v0, v1, a0, a1, t)', 1),
     ('Eigen::Vector3d last_pt = gl_traj.evaluate(0);', 'Eigen::Vector3d last_pt = start_pt;', 1),
     # Fit whole uniform intervals to the guide. The final position, velocity
     # and acceleration must describe the same boundary, even on dense paths.
     ('          for (t = 0; t < time; t += ts)', '''          const int intervals = guided ? static_cast<int>(std::ceil(time / ts)) : 0;
          if (guided) ts = time / intervals;
          t = 0;
          for (int i = 0; guided ? i <= intervals : t < time; ++i, t += ts)''', 1),
     ('            Eigen::Vector3d pt = gl_traj.evaluate(t);', '''            Eigen::Vector3d pt;
            if (guided && i == intervals)
              pt = local_target_pt;
            else
            {
              pt = gl_traj.evaluate(t);
              if (guided) pt += global_data_.getPosition(begin + t);
            }''', 1),
     ('start_end_derivatives.push_back(gl_traj.evaluateVel(0));', 'start_end_derivatives.push_back(start_vel);', 1),
     ('start_end_derivatives.push_back(gl_traj.evaluateAcc(0));', 'start_end_derivatives.push_back(start_acc);', 1),
     ('start_end_derivatives.push_back(gl_traj.evaluateAcc(t));',
      'start_end_derivatives.push_back(guided ? Eigen::Vector3d::Zero().eval() : gl_traj.evaluateAcc(t));', 1))

# Dispatch the native stop spline on entry, including entry from a replan.
# Neither a stale one-shot flag nor the next timer callback owns delivery.
edit('plan_manage/include/plan_manage/scan_replan_fsm.h',
     ('    bool flag_escape_emergency_;', '', 1))
edit('plan_manage/src/scan_replan_fsm.cpp',
     ('flag_escape_emergency_ = true;', '', 3),
     ('      flag_escape_emergency_ = false;', '', 1),
     ('    exec_state_ = new_state;', '''    if (new_state == EMERGENCY_STOP && exec_state_ != EMERGENCY_STOP)
    {
      callEmergencyStop(odom_pos_);
      nav_msgs::msg::Path stopped;
      stopped.header.frame_id = "odom";
      stopped.header.stamp = node_->now();
      trace_pub_->publish(stopped);
    }
    exec_state_ = new_state;''', 1),
     ('        if (planFromCurrentTraj()) // Make a chance',
      '''        // A collision on the stationary stop spline must not bypass
        // the FSM's own standstill and fail-safe recovery conditions.
        if (exec_state_ == EMERGENCY_STOP) return;
        if (planFromCurrentTraj()) // Make a chance''', 1),
     ('''      if (flag_escape_emergency_) // Avoiding repeated calls
      {
        callEmergencyStop(odom_pos_);
      }
      else
''', '', 1))

# EmergencyStop emits a constant spline. Holding a stale position in the
# position servo would command motion again as the body coasts past it.
edit('plan_manage/src/closed_loop_controller.cpp',
     ('    UniformBspline position(points, msg->order, 0.1);', '''    if ((points.colwise() - points.col(0)).isZero(0.0))
    {
      traj_id_ = msg->traj_id;
      receive_traj_ = false;
      publishExecutionFrozen(false);
      publishStop();
      return;
    }
    UniformBspline position(points, msg->order, 0.1);''', 1))

# Foxy uses a single executor for perception, trajectory checks and planning.
# An overrun must leave a turn for queued sensor subscriptions before retry.
edit('plan_manage/src/scan_replan_fsm.cpp',
     ('std::bind(&SCANReplanFSM::execFSMCallback, this)', '''[this]() {
      execFSMCallback();
      if (exec_timer_->is_ready()) exec_timer_->reset();
    }''', 1),
     ('std::bind(&SCANReplanFSM::checkCollisionCallback, this)', '''[this]() {
      checkCollisionCallback();
      if (safety_timer_->is_ready()) safety_timer_->reset();
    }''', 1))

# A failed A* search can erase every segment. Retrying L-BFGS with no
# new direction repeats the same search inside a single executor callback.
edit('bspline_opt/src/bspline_optimizer.cpp',
     ('      /*** Assign parameters to each segment ***/', '''      bool added_direction = false;
      /*** Assign parameters to each segment ***/''', 1),
     ('        //step 3\n        if (got_intersection_id >= 0)\n        {', '''        //step 3
        if (got_intersection_id >= 0)
        {
          added_direction = true;''', 1),
     ('      force_stop_type_ = STOP_FOR_REBOUND;', '''      if (!added_direction) {
        force_stop_type_ = STOP_FOR_ERROR;
        return false;
      }
      force_stop_type_ = STOP_FOR_REBOUND;''', 1))

# RayCaster already emits integer voxel coordinates. Avoid converting each
# traversed cell to a metric center and back. Precompute each axis's wrapped
# offset once per map window. Keep the upstream vote before the early break.
edit('plan_env/include/plan_env/grid_map.h',
     ('  void applyOccupancyUpdate(const Eigen::Vector3i& id, double new_log_odds);',
      '''  void applyOccupancyUpdate(const Eigen::Vector3i& id, double new_log_odds);
  void applyCachedUpdate(const Eigen::Vector3i& id, int addr, double new_log_odds);''', 1))
edit('plan_env/src/grid_map.cpp',
     ('''  const int addr = toAddress(id);
  const bool was_occ''',
      '''  applyCachedUpdate(id, toAddress(id), new_log_odds);
}

void GridMap::applyCachedUpdate(const Eigen::Vector3i& id, int addr, double new_log_odds)
{
  const bool was_occ''', 1),
     ('  Eigen::Vector3d half = Eigen::Vector3d(0.5, 0.5, 0.5);',
      '''  const auto &lo = mp_.map_bound_min_idx_;
  const auto &dims = mp_.map_voxel_num_;
  std::vector<int> offsets(dims.sum());
  int *xs = offsets.data(), *ys = xs + dims.x(), *zs = ys + dims.y();
  for (int i = 0; i < dims.x(); ++i)
    xs[i] = getLocalIndex(lo.x() + i, 0) * dims.y() * dims.z();
  for (int i = 0; i < dims.y(); ++i)
    ys[i] = getLocalIndex(lo.y() + i, 1) * dims.z();
  for (int i = 0; i < dims.z(); ++i)
    zs[i] = getLocalIndex(lo.z() + i, 2);
  const auto address = [&](const Eigen::Vector3i &id) {
    return xs[id.x()-lo.x()] + ys[id.y()-lo.y()] + zs[id.z()-lo.z()];
  };''', 1),
     ('''      Eigen::Vector3d tmp = (ray_pt + half) * mp_.resolution_;
      length = (tmp - md_.ray_pos_).norm();

      vox_idx = setCacheOccupancy(tmp, 0);''',
      '''      const Eigen::Vector3i id = ray_pt.cast<int>();
      if (!isInMap(id)) continue;
      vox_idx = address(id);
      if (++md_.count_hit_and_miss_[vox_idx] == 1)
        md_.cache_voxel_.push(id);''', 1),
     ('    int idx_ctns = toAddress(idx);', '    int idx_ctns = address(idx);', 1),
     ('applyOccupancyUpdate(idx, ', 'applyCachedUpdate(idx, idx_ctns, ', 3),
     ('''      applyCachedUpdate(idx, idx_ctns, mp_.clamp_min_log_);
      continue;''', '''      if (md_.occupancy_buffer_[idx_ctns] != mp_.clamp_min_log_)
        applyCachedUpdate(idx, idx_ctns, mp_.clamp_min_log_);
      continue;''', 1))

# rebuildInflationOffsets emits the same contiguous Z range for every
# accepted XY column. Clip each column once and walk through ring wrap.
edit('plan_env/src/grid_map.cpp',
     ('''  for (const auto& offset : offsets)
  {
    const Eigen::Vector3i inf_id = id + offset;
    if (!isInMap(inf_id))
      continue;

    const int addr = toAddress(inf_id);
    if (ignore_mask && (*ignore_mask)[addr])
      continue;

    cnt_buffer[addr] += delta;
    if (cnt_buffer[addr] < 0)
      cnt_buffer[addr] = 0;
    flag_buffer[addr] = cnt_buffer[addr] > 0 ? 1 : 0;
  }''',
      '''  if (offsets.empty()) return;
  const auto &lo = mp_.map_bound_min_idx_;
  const auto &hi = mp_.map_bound_max_idx_;
  const int first = offsets.front().z(), last = offsets.back().z();
  const int bottom = std::max(lo.z(), id.z() + first);
  const int top = std::min(hi.z(), id.z() + last);
  if (top < bottom) return;
  const int start = getLocalIndex(bottom, 2);
  const int depth = mp_.map_voxel_num_.z();
  for (size_t k = 0; k < offsets.size(); k += last - first + 1)
  {
    const int x = id.x() + offsets[k].x(), y = id.y() + offsets[k].y();
    if (x < lo.x() || x > hi.x() || y < lo.y() || y > hi.y()) continue;
    const int row = toAddressLocal(getLocalIndex(x, 0), getLocalIndex(y, 1), 0);
    int offset = start;
    for (int z = bottom; z <= top; ++z)
    {
      const int addr = row + offset;
      if (++offset == depth) offset = 0;
      if (ignore_mask && (*ignore_mask)[addr]) continue;
      int &count = cnt_buffer[addr];
      count = std::max(0, count + delta);
      flag_buffer[addr] = count > 0;
    }
  }''', 1))

# Optimize the grid translation unit without fast-math or planner-wide flags.
edit('plan_env/CMakeLists.txt',
     ('add_library(plan_env src/grid_map.cpp src/raycast.cpp)',
      '''add_library(plan_env src/grid_map.cpp src/raycast.cpp)
set_source_files_properties(src/grid_map.cpp PROPERTIES COMPILE_OPTIONS "-O3")''', 1))
# Keep occupancy visualization on the input clock. Upstream uses wall time
# even when visCallback is republishing the same frozen map.
# Render a private snapshot off the planning executor. Reuse its two buffers
# only when the previous publication has finished. Never queue stale views.
# Wrap the row once, then walk contiguous z addresses in the original order.
edit('plan_env/src/grid_map.cpp',
     *[(f'''      for (int z = min_cut(2); z <= max_cut(2); ++z)
      {{
        if ({buffer}[toAddress(x, y, z)]''',
        f'''      for (int z = min_cut(2), row = toAddressLocal(getLocalIndex(x, 0), getLocalIndex(y, 1), 0),
               offset = getLocalIndex(z, 2); z <= max_cut(2); ++z)
      {{
        const int address = row + offset;
        if (++offset == mp_.map_voxel_num_(2)) offset = 0;
        if ({buffer}[address]''', 1)
       for buffer in ('md_.occupancy_buffer_', 'inflate_buffer')],
     *[(f'cloud_msg.header.stamp = node_->now();\n  {pub}->publish(cloud_msg);',
        f'cloud_msg.header.stamp = fused_cloud_;\n  {pub}->publish(cloud_msg);', 1)
       for pub in ('map_pub_', 'map_inf_pub_')],
     ('  publishMap();\n  publishMapInflate(true);', '''  const auto tick = std::chrono::steady_clock::now();
  if (tick >= next_display_ && fused_cloud_ != displayed_cloud_ &&
      (map_pub_->get_subscription_count() || map_inf_pub_->get_subscription_count()) &&
      (!display_job_.valid() || display_job_.wait_for(std::chrono::seconds(0)) == std::future_status::ready)) {
    if (display_job_.valid()) display_job_.get();
    if (!display_) display_ = std::make_shared<GridMap>();
    auto view = display_;
    view->mp_.map_voxel_num_ = mp_.map_voxel_num_;
    view->mp_.map_bound_min_idx_ = mp_.map_bound_min_idx_;
    view->mp_.map_bound_max_idx_ = mp_.map_bound_max_idx_;
    view->mp_.min_occupancy_log_ = mp_.min_occupancy_log_;
    view->mp_.resolution_ = mp_.resolution_;
    view->mp_.vis_height_ = mp_.vis_height_;
    view->mp_.frame_id_ = mp_.frame_id_;
    view->md_.has_ray_pose_ = md_.has_ray_pose_;
    view->md_.ray_pos_ = md_.ray_pos_;
    view->md_.occupancy_buffer_ = md_.occupancy_buffer_;
    view->md_.occupancy_buffer_inflate_ = md_.occupancy_buffer_inflate_;
    view->map_pub_ = map_pub_;
    view->map_inf_pub_ = map_inf_pub_;
    view->fused_cloud_ = fused_cloud_;
    displayed_cloud_ = fused_cloud_;
    next_display_ = tick + std::chrono::milliseconds(250);
    display_job_ = std::async(std::launch::async, [view]() {
      view->publishMap();
      view->publishMapInflate(true);
    });
  }''', 1))
edit('plan_env/include/plan_env/grid_map.h',
     ('  inline double getResolution();', '''  inline double getResolution();
  std::chrono::steady_clock::time_point next_display_{};
  std::shared_ptr<GridMap> display_;
  std::future<void> display_job_;
  builtin_interfaces::msg::Time displayed_cloud_{};''', 1))

# Sample actual OPEN pops in order and successful subpaths, including searches
# triggered inside L-BFGS. Bound observer work without pruning planner nodes.
edit('path_searching/include/path_searching/dyn_a_star.h',
     ('\tAStar(){};', '''    bool tracing = false;
    std::vector<Eigen::Vector3d> expanded;
    std::vector<std::vector<Eigen::Vector3d>> detours;
    AStar(){};''', 1))
edit('path_searching/src/dyn_a_star.cpp',
     ('        openSet_.pop();', '''        openSet_.pop();
        if (tracing && expanded.size() < 512)
            expanded.push_back(Index2Coord(current->index));''', 1),
     ('            gridPath_ = retrievePath(current);', '''            gridPath_ = retrievePath(current);
            if (tracing && detours.size() < 8) detours.push_back(getPath());''', 1))
edit('plan_manage/include/plan_manage/planner_manager.h',
     ('#include <stdlib.h>', '''#include <stdlib.h>
#include <sensor_msgs/msg/point_cloud.hpp>''', 1),
     ('    GridMap::Ptr grid_map_;', '''    GridMap::Ptr grid_map_;
    rclcpp::Publisher<sensor_msgs::msg::PointCloud>::SharedPtr attempts_;
    std::chrono::steady_clock::time_point next_attempt_{};''', 1))
edit('plan_manage/src/planner_manager.cpp',
     ('    visualization_ = vis;', '''    visualization_ = vis;
    attempts_ = node_->create_publisher<sensor_msgs::msg::PointCloud>("attempts", rclcpp::SensorDataQoS());''', 1),
     ('    vector<vector<Eigen::Vector3d>> a_star_paths;', '''    auto search = bspline_optimizer_rebound_->a_star_;
    const auto tick = std::chrono::steady_clock::now();
    search->tracing = tick >= next_attempt_ && attempts_->get_subscription_count() != 0;
    search->expanded.clear();
    search->detours.clear();
    const auto attempted_at = node_->now();
    vector<vector<Eigen::Vector3d>> a_star_paths;''', 1),
     ('    if (!flag_step_1_success)', '''    if (search->tracing) {
      search->tracing = false;
      next_attempt_ = tick + std::chrono::milliseconds(100);
      sensor_msgs::msg::PointCloud msg;
      msg.header.frame_id = "odom";
      msg.header.stamp = attempted_at;
      msg.channels.resize(1);
      auto &channel = msg.channels.front();
      channel.name = "stage";
      auto append = [&](const Eigen::Vector3d &p, int stage) {
        geometry_msgs::msg::Point32 q;
        q.x = p.x(); q.y = p.y(); q.z = p.z();
        msg.points.push_back(q);
        channel.values.push_back(stage);
      };
      for (const auto &p : search->expanded) append(p, 0);
      for (const auto &p : point_set) append(p, 1);
      int branch = 4;
      for (const auto &path : search->detours) {
        for (const auto &p : path) append(p, branch);
        ++branch;
      }
      // The rebound result may still fail refinement. Only /spline is final.
      if (ctrl_pts.cols() >= 4 && ctrl_pts.allFinite() && ts > 0 && std::isfinite(ts)) {
        UniformBspline trial(ctrl_pts, 3, ts);
        for (int i=0; i<=40; ++i)
          append(trial.evaluateDeBoorT(trial.getTimeSum()*i/40.), flag_step_1_success ? 2 : 3);
      }
      attempts_->publish(msg);
    }
    if (!flag_step_1_success)''', 1))
