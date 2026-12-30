#pragma once

#include <algorithm>
#include <cstdint>
#include <deque>
#include <stdexcept>
#include <utility>
#include <vector>

// JT128 returns are ordered across messages. Keep the unconsumed suffix
// in its original scan, even when several exposures fall inside that scan.
class ExposureBuffer {
  std::deque<std::vector<uint64_t>> times;
  size_t cursor = 0;
  uint64_t start = 0;

public:
  void append(std::vector<uint64_t> ns, uint64_t header) {
    if (ns.empty() || !std::is_sorted(ns.begin(), ns.end()) ||
        (!times.empty() && ns.front() < times.back().back()))
      throw std::runtime_error("Empty or out-of-order JT128 timestamps");
    if (times.empty()) start = std::min(header, ns.front());
    times.push_back(std::move(ns));
  }

  uint64_t latest() const { return times.back().back(); }

  template<class Scans, class Headers, class Cloud>
  void take(uint64_t end, Scans &scans, Headers &headers, Cloud &out) {
    if (times.empty() || end <= start || end > latest() ||
        times.size() != scans.size() || times.size() != headers.size())
      throw std::runtime_error("Unsynchronized FAST-LIVO2 exposure");

    out.clear();
    // [start, end) always leaves at least the last return in the queue.
    // Convert to FAST-LIVO2's float milliseconds only after assigning a point.
    while (true) {
      const auto &ns = times.front();
      const auto &points = scans.front()->points;
      if (points.size() != ns.size())
        throw std::runtime_error("JT128 timestamps lost during preprocessing");
      while (cursor < ns.size() && ns[cursor] < end) {
        auto point = points[cursor];
        point.curvature = static_cast<float>((ns[cursor] - start) * 1e-6);
        out.push_back(point);
        ++cursor;
      }
      if (cursor < ns.size()) break;
      cursor = 0;
      times.pop_front();
      scans.pop_front();
      headers.pop_front();
    }
    start = end;
  }
};
