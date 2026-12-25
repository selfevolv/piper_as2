#pragma once
#include <fstream>
#include <string>

// Loopback builds lack libpcl_io's VTK and OpenNI dependencies.
// Pack FAST-LIO's PointXYZINormal after its voxel filter, without padding.
// The deployed node uses PCL directly.
namespace pcl {
struct PCDWriter {
  template<class Cloud> int writeBinary(const std::string &path, const Cloud &cloud) {
    if (cloud.empty()) return -1;
    std::ofstream out(path, std::ios::binary);
    out << "VERSION 0.7\nFIELDS x y z intensity normal_x normal_y normal_z curvature\n"
           "SIZE 4 4 4 4 4 4 4 4\nTYPE F F F F F F F F\nCOUNT 1 1 1 1 1 1 1 1\n"
           "WIDTH " << cloud.size() << "\nHEIGHT 1\nVIEWPOINT 0 0 0 1 0 0 0\nPOINTS "
        << cloud.size() << "\nDATA binary\n";
    for (const auto &p : cloud) {
      const float fields[] = {p.x, p.y, p.z, p.intensity, p.normal_x, p.normal_y, p.normal_z, p.curvature};
      out.write(reinterpret_cast<const char *>(fields), sizeof(fields));
    }
    out.close();
    return out ? 0 : -1;
  }
};
}
