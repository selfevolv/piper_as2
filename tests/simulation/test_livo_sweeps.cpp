// Standalone regression for the FAST-LIVO2 adapter. Only Eigen is required.
#include "../../simulation/fastlivo2/exposure.hpp"
#include "../../simulation/fastlivo2/sweeps.hpp"
#include <cassert>

static void checkExposureCuts() {
  struct Point { int id; float curvature; };
  struct Scan { std::vector<Point> points; };
  Scan a{{{1,0}, {2,0}, {3,0}, {4,0}, {5,0}}}, b{{{6,0}}}, c{{{7,0}, {8,0}}};
  std::deque<Scan*> scans{&a};
  constexpr uint64_t t = 1700000000000000000ULL;
  std::deque<uint64_t> headers{t};
  std::vector<Point> out;
  ExposureBuffer cuts;
  cuts.append({t, t+9999999, t+10000000, t+10000000, t+30000000}, t);

  // A single scan crosses several exposures, including an empty interval.
  cuts.take(t+10000000, scans, headers, out);
  assert(out.size() == 2 && out[0].id == 1 && out[1].id == 2);
  cuts.take(t+20000000, scans, headers, out);
  assert(out.size() == 2 && out[0].id == 3 && out[1].id == 4);
  assert(out[0].curvature == 0 && out[1].curvature == 0);
  cuts.take(t+30000000, scans, headers, out);
  assert(out.empty() && scans.front() == &a);

  // A longer interval joins the suffix, a full scan and the next prefix.
  scans.insert(scans.end(), {&b, &c});
  headers.insert(headers.end(), {t+40000000, t+50000000});
  cuts.append({t+40000000}, headers[1]);
  cuts.append({t+50000000, t+60000000}, headers[2]);
  cuts.take(cuts.latest(), scans, headers, out);
  assert(out.size() == 3 && scans.size() == 1 && scans.front() == &c);
  assert(headers.size() == 1 && headers.front() == t+50000000);
  for (int i = 0; i < 3; ++i)
    assert(out[i].id == i+5 && out[i].curvature == 10*i);
}

int main() {
  checkExposureCuts();
  SweepBuffer scans;
  const Eigen::Matrix3d identity = Eigen::Matrix3d::Identity();
  const Eigen::Vector3d origin = Eigen::Vector3d::Zero();
  scans.begin(2, 10);
  scans.begin(3, 20);
  scans.begin(1, 30);
  // IMU startup lost the first point. Its tail must not enter scan two.
  assert(scans.update(1, {}, 5, identity, origin).empty());
  assert(scans.update(2, {9,9,9, 2,0,0}, 15, identity, origin).empty());

  // Rotate 90 degrees and translate by one metre. The earlier body point
  // (2,0,0) should now be (0,-1,0). The next scan must remain buffered.
  Eigen::Matrix3d turn;
  turn << 0,-1,0, 1,0,0, 0,0,1;
  const Eigen::Vector3d position(1,0,0);
  const auto body = scans.update(3, {0,0,1, 0,2,0, 3,0,0}, 25, turn, position);
  assert(body == std::vector<float>({0,-1,0, 0,0,1, 0,2,0}));
  scans.begin(2, 40);
  scans.begin(2, 50);
  const auto gap = scans.update(4, {0,1,2, 3,4,5, 6,7,8, 9,10,11}, 50, identity, origin);
  assert(gap == std::vector<float>({1,3,0, 0,1,2, 3,4,5, 6,7,8, 9,10,11}));
}
