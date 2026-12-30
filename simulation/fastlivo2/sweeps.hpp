#pragma once

#include <Eigen/Core>
#include <algorithm>
#include <cstdint>
#include <deque>
#include <stdexcept>
#include <vector>

// JT128 messages arrive in return time order. The patched LIVO
// synchronizer splits that sequence at exposures and deskews it in place.
// Track message boundaries after filtering, independently of camera cadence.
class SweepBuffer {
  struct Sweep {
    size_t remaining;
    uint64_t end;
    bool valid = true;
    std::vector<Eigen::Vector3d> world{};
  };
  std::deque<Sweep> queue;

public:
  void begin(size_t count, uint64_t end) {
    if (!count || (!queue.empty() && end <= queue.back().end))
      throw std::runtime_error("Empty or out-of-order JT128 scan");
    queue.push_back({count, end});
  }

  // Empty XYZ during IMU initialization invalidates the whole affected sweep,
  // even if its tail later receives a pose. Never join across that boundary.
  std::vector<float> update(size_t consumed, const std::vector<float> &xyz,
                            uint64_t stamp, const Eigen::Matrix3d &rotation,
                            const Eigen::Vector3d &position) {
    if (!xyz.empty() && xyz.size() != 3 * consumed)
      throw std::runtime_error("FAST-LIVO2 deskew changed the return count");
    size_t offset = 0;
    for (auto &scan : queue) {
      if (offset == consumed) break;
      const size_t n = std::min(scan.remaining, consumed - offset);
      if (!n) continue;
      if (xyz.empty()) scan.valid = false;
      if (scan.valid) {
        scan.world.reserve(scan.world.size() + scan.remaining);
        for (size_t i = offset; i < offset + n; ++i) {
          Eigen::Map<const Eigen::Vector3f> point(xyz.data() + 3*i);
          scan.world.emplace_back(rotation * point.cast<double>() + position);
        }
      }
      scan.remaining -= n;
      offset += n;
    }
    if (offset != consumed)
      throw std::runtime_error("FAST-LIVO2 lost JT128 scan boundaries");

    // A camera gap can close multiple sweeps. Emit them once, together, at
    // the first covered exposure in its post-VIO body frame.
    std::vector<float> body;
    while (!queue.empty() && !queue.front().remaining && queue.front().end <= stamp) {
      const auto &scan = queue.front();
      if (scan.valid) {
        body.reserve(body.size() + 3 * scan.world.size());
        for (const auto &world : scan.world) {
          const Eigen::Vector3f p = (rotation.transpose() * (world - position)).cast<float>();
          body.insert(body.end(), p.data(), p.data() + 3);
        }
      }
      queue.pop_front();
    }
    return body;
  }
};
