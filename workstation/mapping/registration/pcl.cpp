#include <pybind11/eigen.h>
#include <pcl/filters/voxel_grid.h>
#include <pcl/registration/icp.h>
#include <pcl/segmentation/sac_segmentation.h>

using Cloud = pcl::PointCloud<pcl::PointXYZ>;
using XYZ = Eigen::Matrix<float, Eigen::Dynamic, 3, Eigen::RowMajor>;

Cloud::Ptr cloud(const XYZ& xyz) {
    if (!xyz.rows() || !xyz.allFinite()) throw std::invalid_argument("invalid XYZ data");
    auto points = pcl::make_shared<Cloud>();
    points->reserve(xyz.rows());
    for (Eigen::Index i = 0; i < xyz.rows(); ++i)
        points->emplace_back(xyz(i, 0), xyz(i, 1), xyz(i, 2));
    return points;
}

PYBIND11_MODULE(_as2pcl, m) {
    namespace py = pybind11;
    m.def("voxel", [](const XYZ& xyz, float size) {
        if (!(size > 0)) throw std::invalid_argument("invalid voxel size");
        pcl::VoxelGrid<pcl::PointXYZ> grid;
        grid.setInputCloud(cloud(xyz));
        grid.setLeafSize(size, size, size);
        Cloud out;
        grid.filter(out);
        if (out.empty()) return XYZ(0, 3);
        return XYZ(out.getMatrixXfMap(3, 4, 0).transpose());
    }, py::call_guard<py::gil_scoped_release>());

    m.def("floor", [](const XYZ& xyz, const Eigen::Vector3f& up) {
        pcl::SACSegmentation<pcl::PointXYZ> seg;
        seg.setInputCloud(cloud(xyz));
        seg.setModelType(pcl::SACMODEL_PERPENDICULAR_PLANE);
        seg.setMethodType(pcl::SAC_RANSAC);
        seg.setAxis(up);
        seg.setEpsAngle(std::acos(.97));
        seg.setDistanceThreshold(.035);
        seg.setOptimizeCoefficients(true);
        pcl::PointIndices inliers;
        pcl::ModelCoefficients plane;
        seg.segment(inliers, plane);
        if (inliers.indices.size() < 100 || plane.values.size() != 4)
            throw std::invalid_argument("insufficient floor support");
        return Eigen::Vector4f(plane.values.data());
    }, py::call_guard<py::gil_scoped_release>());

    m.def("align", [](const XYZ& points, const XYZ& target, const Eigen::Matrix4f& guess,
                      double radius, int rounds, double tolerance) {
        if (!guess.allFinite()) throw std::invalid_argument("invalid initial pose");
        pcl::IterativeClosestPoint<pcl::PointXYZ, pcl::PointXYZ> icp;
        icp.setInputSource(cloud(points));
        icp.setInputTarget(cloud(target));
        icp.setMaxCorrespondenceDistance(radius);
        icp.setMaximumIterations(rounds);
        icp.setTransformationEpsilon(tolerance * tolerance);
        icp.setTransformationRotationEpsilon(1 - tolerance * tolerance / 2);
        icp.getConvergeCriteria()->setFailureAfterMaximumIterations(true);
        Cloud aligned;
        icp.align(aligned, guess);
        std::vector<int> ids(1);
        std::vector<float> distances(1);
        std::vector<bool> seen(target.rows());
        int matches = 0, distinct = 0;
        double sum = 0;
        for (const auto& point : aligned) {
            if (icp.getSearchMethodTarget()->nearestKSearch(point, 1, ids, distances) &&
                distances[0] <= radius * radius) {
                sum += distances[0];
                ++matches;
                if (!seen[ids[0]]) ++distinct;
                seen[ids[0]] = true;
            }
        }
        return std::make_tuple(icp.getFinalTransformation(), icp.hasConverged(),
                               matches, distinct, std::sqrt(sum / std::max(1, matches)));
    }, py::call_guard<py::gil_scoped_release>());
}
