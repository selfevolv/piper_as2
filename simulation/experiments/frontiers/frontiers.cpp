// Explore Lite search only. No action client, executor, velocity output or cancellation.
#include <explore/frontier_search.h>
#include <cmath>
#include <cstdint>

extern "C" int search(unsigned int cols, unsigned int rows, double resolution,
                      double ox, double oy, const int8_t * cells, double x, double y,
                      double diameter, double * out, int capacity) noexcept {
    try {
        nav2_costmap_2d::Costmap2D costmap(cols, rows, resolution, ox, oy);
        auto * dst = costmap.getCharMap();
        for (size_t i=0; i<size_t(cols)*rows; ++i)
            dst[i] = cells[i] < 0 ? 255 : (cells[i] == 0 ? 0 : 254);
        geometry_msgs::msg::Point start;
        start.x = x;
        start.y = y;
        frontier_exploration::FrontierSearch finder(&costmap, 1., 1., diameter,
                                                   rclcpp::get_logger("as2_frontiers"));
        int n=0;
        for (auto & f : finder.searchFrom(start)) {
            if (n == capacity) break;
            out[3*n] = f.middle.x;
            out[3*n+1] = f.middle.y;
            out[3*n+2] = f.size * resolution;
            ++n;
        }
        return n;
    } catch (...) {return -1;}
}
