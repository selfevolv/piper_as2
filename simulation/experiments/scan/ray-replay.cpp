// Standalone GridMap replay. run-rays.sh supplies the private instrumented copy.
#include <sensor_msgs/point_cloud2_iterator.hpp>
static bool continue_ray = false;
#include "grid_map.cpp"
#include <chrono>
#include <iostream>

struct RayReplay {
  static void run(rclcpp::Node &node) {
    GridMap grid;
    grid.initMap(&node);
    using Clock = std::chrono::steady_clock;
    unsigned count, frame = 0;
    while (std::cin.read(reinterpret_cast<char *>(&count), sizeof(count))) {
      double origin[3];
      std::cin.read(reinterpret_cast<char *>(origin), sizeof(origin));
      auto pose = std::make_shared<nav_msgs::msg::Odometry>();
      auto &p = pose->pose.pose;
      p.orientation.w = 1.;
      p.position.x = origin[0];
      p.position.y = origin[1];
      p.position.z = origin[2];
      auto cloud = std::make_shared<sensor_msgs::msg::PointCloud2>();
      cloud->header.frame_id = "odom";
      cloud->header.stamp = node.now();
      pose->header = cloud->header;
      sensor_msgs::PointCloud2Modifier modifier(*cloud);
      modifier.setPointCloud2Fields(3, "x", 1, 7, "y", 1, 7, "z", 1, 7);
      cloud->height = 1;
      modifier.resize(count);
      if (!std::cin.read(reinterpret_cast<char *>(cloud->data.data()), count * 12))
        throw std::runtime_error("Incomplete frame");
      // Both runs start from exactly the same stock occupancy and inflation.
      continue_ray = ++frame > 12 && std::getenv("SCAN_REPLAY_FULL") != nullptr;
      const auto start = Clock::now();
      grid.pairLidar(cloud, pose);
      const auto ms = std::chrono::duration<double, std::milli>(Clock::now()-start).count();
      if (grid.fused_cloud_ != cloud->header.stamp)
        throw std::runtime_error("Frame was not fused");
      int occupied = 0;
      for (int y=-4; y<4; ++y)
        for (int z=4; z<14; ++z)
          occupied += grid.getOccupancy(Eigen::Vector3i(20,y,z));
      std::cout << "frame " << occupied << ' '
                << grid.getInflateOccupancy(Eigen::Vector3d(.845,0,.4),0.) << ' '
                << ms << '\n';
    }
  }
};

int main(int argc, char **argv) {
  rclcpp::init(argc, argv);
  rclcpp::Node node("scan_planner_node","/as2_scan");
  RayReplay::run(node);
  rclcpp::shutdown();
}
