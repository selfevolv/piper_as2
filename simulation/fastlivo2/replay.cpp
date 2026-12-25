// Offline equivalent of LIVMapper::run. Use the post-visual state and the
// full body scan, not the wall-clock stamped, FOV-limited RGB publication.
#include "LIVMapper.h"
#include <rosbag/bag.h>
#include <rosbag/view.h>
#include <filesystem>

int main(int argc, char **argv) {
  ros::init(argc, argv, "laserMapping");
  if (argc != 3) return 2;
  ros::NodeHandle nh;
  image_transport::ImageTransport it(nh);
  LIVMapper mapper(nh);
  mapper.initializeSubscribersAndPublishers(nh, it);
  rosbag::Bag bag(argv[1], rosbag::bagmode::Read);
  std::filesystem::path output(argv[2]);
  std::ofstream poses, scans;
  poses.exceptions(std::ios::failbit | std::ios::badbit);
  scans.exceptions(std::ios::failbit | std::ios::badbit);
  poses.open(output / "poses.txt");
  scans.open(output / "body.f32", std::ios::binary);
  poses << std::setprecision(17);
  std::deque<uint64_t> exposure;
  std::vector<float> xyz;
  size_t pairs = 0;
  for (const auto &event : rosbag::View(bag)) {
    if (auto cloud = event.instantiate<sensor_msgs::PointCloud2>()) {
      mapper.standard_pcl_cbk(cloud);
      if (mapper.lid_raw_data_buffer.empty() || mapper.lid_raw_data_buffer.back()->empty())
        throw std::runtime_error("Empty JT128 scan after preprocessing");
    } else if (auto imu = event.instantiate<sensor_msgs::Imu>()) {
      mapper.imu_cbk(imu);
    } else if (auto image = event.instantiate<sensor_msgs::Image>()) {
      mapper.img_cbk(image);
      if (mapper.img_buffer.size() > exposure.size())
        exposure.push_back(image->header.stamp.toNSec());
    } else {
      throw std::runtime_error("Unexpected input type");
    }

    auto &group = mapper.LidarMeasures;
    while (!exposure.empty()) {
      const auto stamp = exposure.front();
      const bool ready = mapper.sync_packages(group);
      const bool consumed = mapper.img_buffer.size() < exposure.size();
      if (consumed) exposure.pop_front();
      if (!ready) {
        if (consumed) continue;
        break;
      }
      mapper.handleFirstFrame();
      mapper.processImu();
      mapper.stateEstimationAndMapping();
      if (group.lio_vio_flg == LIO) {
        // VIO clears feats_undistort. AS2 uses identity LiDAR-to-IMU.
        xyz.clear();
        for (const auto &p : *mapper.feats_undistort)
          xyz.insert(xyz.end(), {p.x, p.y, p.z});
      } else if (group.lio_vio_flg == VIO && !xyz.empty()) {
        const auto &state = mapper._state;
        Eigen::Quaterniond q(state.rot_end);
        poses << stamp << ' ' << state.pos_end.transpose() << ' '
              << q.coeffs().transpose() << ' ' << xyz.size()/3 << '\n';
        scans.write(reinterpret_cast<const char*>(xyz.data()), xyz.size()*sizeof(float));
        xyz.clear();
        ++pairs;
      }
    }
  }
  poses.close();
  scans.close();
  if (!pairs) throw std::runtime_error("No synchronized FAST-LIVO2 output");
  return 0;
}
