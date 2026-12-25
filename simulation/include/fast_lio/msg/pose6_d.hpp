#pragma once
#include <array>

// Internal IMU history only. Matches msg/Pose6D.msg, never serialized by ROS.
namespace fast_lio::msg {
struct Pose6D {
  double offset_time{};
  std::array<double, 3> acc{}, gyr{}, vel{}, pos{};
  std::array<double, 9> rot{};
};
}
