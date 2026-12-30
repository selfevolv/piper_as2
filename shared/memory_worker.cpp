// Standalone RTAB-Map Core process. No ROS graph or TF publisher.
#include <rtabmap/core/Rtabmap.h>
#include <rtabmap/core/SensorData.h>
#include <rtabmap/core/Statistics.h>
#include <rtabmap/utilite/ULogger.h>
#include <rtabmap/core/Memory.h>
#include <rtabmap/core/Signature.h>
#include <rtabmap/core/LocalGrid.h>
#include <rtabmap/core/LocalGridMaker.h>
#include <rtabmap/core/global_map/OccupancyGrid.h>
#include <rtabmap/core/util3d_mapping.h>
#include <rtabmap/core/util3d_transforms.h>
#include <filesystem>
#include <array>
#include <cmath>
#include <cstdlib>
#include <fstream>
#include <memory>
#include <iostream>
#include <stdexcept>

using namespace rtabmap;

namespace fs = std::filesystem;

// Project the nearest measured endpoint per half degree at the original body heights.
// RTAB-Map traces rays and assembles the occupancy grid with its optimized graph.
void projectBeams(LocalGridCache & cache, int id, const cv::Mat & scan, double mount) {
    std::array<cv::Vec2f,720> beams{};
    for (int i=0; i<scan.cols; ++i) {
        const auto & p = scan.at<cv::Vec3f>(0,i);
        if (p[2]+mount <= .065 || p[2]+mount >= .62) continue;
        int k = (std::lround(std::atan2(p[1],p[0])*360/M_PI)+720)%720;
        cv::Vec2f xy(p[0],p[1]);
        if (!beams[k].dot(beams[k]) || xy.dot(xy) < beams[k].dot(beams[k])) beams[k] = xy;
    }
    std::vector<cv::Vec2f> hits;
    for (auto & p : beams) if (p.dot(p)>0) hits.push_back(p);
    if (hits.empty()) return;
    cv::Mat empty, obstacles;
    util3d::occupancy2DFromLaserScan(cv::Mat(hits).reshape(2,1), cv::Mat(), cv::Point3f(),
                                      empty, obstacles, .05f);
    cache.add(id, cv::Mat(), obstacles, empty, .05f);
}

void snapshot(OccupancyGrid & grid, const std::map<int,Transform> & poses, const fs::path & dir) {
    grid.update(poses);
    float x, y;
    cv::Mat pixels = grid.getMap(x,y);
    if (pixels.empty()) return;
    if (!pixels.isContinuous()) pixels = pixels.clone();
    double header[] = {x,y,double(pixels.rows),double(pixels.cols)};
    std::ofstream out(dir/"grid.part", std::ios::binary);
    out.exceptions(std::ios::failbit | std::ios::badbit);
    out.write(reinterpret_cast<char*>(header), sizeof(header));
    out.write(reinterpret_cast<char*>(pixels.data), pixels.total());
    out.close();
    fs::rename(dir/"grid.part", dir/"grid.bin");
}

int main(int argc, char **argv) {
    const bool visual = argc == 6 && std::string(argv[5]) == "--visual";
    if (argc != 3 && argc != 5 && !visual) return 2;
    const bool mapping = argc >= 5;
    const fs::path dir(mapping ? argv[3] : ".");
    const double mount = mapping ? std::stod(argv[4]) : 0;
    ULogger::setLevel(ULogger::kError);
    cv::setNumThreads(1);
    Rtabmap slam;
    ParametersMap config{
        {"DbSqlite3/InMemory","false"}, {"DbSqlite3/JournalMode","0"},
        {"DbSqlite3/Synchronous","2"}, {"Rtabmap/MemoryThr","64"},
        {"Mem/STMSize","5"}, {"Mem/IncrementalMemory","true"},
        {"Mem/NotLinkedNodesKept","false"}, {"Kp/MaxFeatures","-1"},
        {"Reg/Strategy","1"}, {"Reg/Force3DoF","true"},
        {"RGBD/ProximityBySpace","true"}, {"RGBD/ProximityPathMaxNeighbors","3"},
        {"RGBD/LocalRadius","1.0"},
        {"Optimizer/Strategy","1"}, {"Icp/VoxelSize","0.08"},
        {"Icp/MaxCorrespondenceDistance","0.18"}
    };
    if (visual) {
        config.erase("Kp/MaxFeatures");
        config["Reg/Strategy"] = "2"; // RTAB-Map VisIcp
        config["Grid/Sensor"] = "0"; // Navigation geometry stays laser-based.
    }
    LocalGridCache cache;
    std::unique_ptr<LocalGridMaker> native;
    if (mapping) {
        // A new survey may start near the oldest keyframes, outside the last working set.
        config["Mem/InitWMWithAllNodes"] = "true";
        config["RGBD/LinearUpdate"] = "0.0";
        config["RGBD/AngularUpdate"] = "0.0";
        config["Grid/CellSize"] = "0.05";
        const char * profile = std::getenv("AS2_RTAB_NATIVE_GRID");
        if (profile && std::string(profile) == "1") {
            // Segment each scan relative to the floor. Clear the footprint
            // only when assembling the grid from graph poses (preview and export).
            ParametersMap params{
                {"Grid/Sensor","0"}, {"Grid/3D","false"},
                {"Grid/CellSize",config.at("Grid/CellSize")}, {"Grid/MaxObstacleHeight","0.62"}
            };
            config["GridGlobal/FootprintRadius"] = "0.075";
            native = std::make_unique<LocalGridMaker>(params);
        }
    }
    auto addLayer = [&](LocalGridCache & target, int id, const cv::Mat & scan) {
        if (!native) return projectBeams(target, id, scan, mount);
        LaserScan lidar(scan, scan.cols, 0.f, LaserScan::kXYZ, Transform(0,0,mount,0,0,0));
        SensorData data(lidar, cv::Mat(), cv::Mat(), CameraModel(), id);
        cv::Mat ground, obstacles, empty;
        cv::Point3f viewpoint;
        native->createLocalMap(Signature(data), ground, obstacles, empty, viewpoint);
        target.add(id, ground, obstacles, empty, native->getCellSize(), viewpoint);
    };
    OccupancyGrid grid(&cache, config);
    slam.init(config, argv[1]);
    const int previous = slam.getLastLocationId();
    bool joined = previous <= 0;
    if (mapping && previous > 0) {
        std::map<int,Transform> poses;
        std::multimap<int,Link> links;
        slam.getGraph(poses, links, true, true);
        for (const auto & [id,p] : poses) {
            if (id <= 0) continue;
            Signature s = slam.getSignatureCopy(id, false, true, false, false, false, false);
            s.sensorData().uncompressData();
            const auto & raw = s.sensorData().laserScanRaw();
            if (!raw.empty()) addLayer(cache, id, raw.data());
        }
        snapshot(grid, poses, dir);
    }
    if (previous > 0) slam.triggerNewMap();
    std::ofstream log(argv[2]);
    log.exceptions(std::ios::badbit | std::ios::failbit);
    log << "previous " << previous << std::endl;
    const char * session = std::getenv("AS2_RTAB_SESSION_GRID");
    const bool sessionOnly = session && std::string(session) == "1";
    std::map<int,Transform> current;
    double h[5], stamp = 0;
    while (std::cin.read(reinterpret_cast<char*>(h), sizeof(h))) {
        for (double value : h) if (!std::isfinite(value)) return 3;
        if (h[0] <= stamp || h[4] < 30 || h[4] > 1000000 || h[4] != std::floor(h[4])) return 4;
        stamp = h[0];
        cv::Mat scan(1, static_cast<int>(h[4]), CV_32FC3);
        if (!std::cin.read(reinterpret_cast<char*>(scan.data), scan.total()*scan.elemSize())) return 5;
        cv::Mat image, depth;
        CameraModel model;
        if (visual) {
            uint32_t size[2];
            double k[4];
            cv::Mat local(3, 4, CV_32FC1);
            if (!std::cin.read(reinterpret_cast<char*>(size), sizeof(size)) ||
                size[0] != 1280 || size[1] != 720 ||
                !std::cin.read(reinterpret_cast<char*>(k), sizeof(k)) ||
                !std::cin.read(reinterpret_cast<char*>(local.data), 12*sizeof(float))) return 12;
            image.create(size[1], size[0], CV_8UC3);
            depth.create(image.size(), CV_32FC1);
            if (!std::cin.read(reinterpret_cast<char*>(image.data), image.total()*image.elemSize()) ||
                !std::cin.read(reinterpret_cast<char*>(depth.data), depth.total()*depth.elemSize())) return 12;
            model = CameraModel(k[0], k[1], k[2], k[3], Transform(local), 0, image.size());
        }
        SensorData frame(LaserScan(scan, scan.cols, 0.f, LaserScan::kXYZ),
                         image, depth, model, 0, stamp);
        if (!slam.process(frame, Transform(h[1], h[2], h[3]), .001f, .0001f)) return 6;
        if (mapping) {
            int id = slam.getLastLocationId();
            if (sessionOnly) current.emplace(id, Transform());
            addLayer(cache, id, scan);
            if (joined && (id == 1 || id%4 == 0)) snapshot(grid, slam.getLocalOptimizedPoses(), dir);
        }
        // Only join sessions near the independent map registration, after a second
        // scan-to-scan check. A non-match leaves a separate graph, never a TF jump.
        if (!joined) {
            const auto * mem = slam.getMemory();
            const auto * now = mem->getSignature(slam.getLastLocationId());
            const Signature * best = nullptr;
            float distance = .35f;
            if (now) for (int id : slam.getWM()) {
                if (id <= 0 || id > previous) continue;
                const auto * old = mem->getSignature(id);
                if (!old) continue;
                Transform delta = old->getPose().inverse()*now->getPose();
                if (delta.getNorm() < distance && std::abs(delta.theta()) < .35f) {
                    best = old;
                    distance = delta.getNorm();
                }
            }
            if (best) {
                Transform guess = best->getPose().inverse()*now->getPose();
                Signature archived = slam.getSignatureCopy(best->id(), false, true, false, false, false, false);
                archived.sensorData().uncompressData();
                Transform fit = mem->computeIcpTransform(archived, *now, guess);
                log << "match " << best->id() << ' ' << distance << ' ' << !fit.isNull() << std::endl;
                if (!fit.isNull()) {
                    Transform delta = guess.inverse()*fit;
                    if (delta.getNorm() < .08f && std::abs(delta.theta()) < .05f) {
                        int a = best->id(), b = now->id();
                        joined = slam.addLink(Link(a, b, Link::kUserClosure, fit,
                                                   cv::Mat::eye(6,6,CV_64FC1)*400.));
                        if (joined) log << "join " << a << ' ' << b << std::endl;
                    }
                }
            }
        }
        auto & stats = slam.getStatistics();
        log << "frame " << slam.getLastLocationId() << ' ' << slam.getWMSize() << ' '
            << stats.proximityDetectionId() << ' ' << slam.getLoopClosureId() << ' '
            << slam.getLocalOptimizedPoses().size() << std::endl;
    }
    if (!std::cin.eof() || std::cin.gcount()) return 7;
    for (auto & [id, p] : slam.getLocalOptimizedPoses()) {
        if (id > 0) log << "pose " << id << ' ' << p.x() << ' ' << p.y() << ' ' << p.theta() << '\n';
    }
    if (mapping) {
        std::map<int,Transform> poses;
        std::multimap<int,Link> links;
        slam.getGraph(poses, links, true, true);
        if (sessionOnly) {
            for (auto & [id, pose] : current) pose = poses.at(id);
            poses.swap(current);
        }
        if (poses.empty()) return 8;
        std::ofstream out(dir/"xyz.bin", std::ios::binary);
        out.exceptions(std::ios::failbit | std::ios::badbit);
        std::ofstream rays(dir/"rays.txt");
        rays.exceptions(std::ios::failbit | std::ios::badbit);
        rays.precision(12);
        LocalGridCache finalCache;
        float extent = 0;
        for (auto & [id,p] : poses) {
            if (id <= 0) continue;
            Signature s = slam.getSignatureCopy(id, false, true, false, false, false, false);
            log << "trace " << s.mapId() << ' ' << p.x() << ' ' << p.y() << '\n';
            s.sensorData().uncompressData();
            const LaserScan & raw = s.sensorData().laserScanRaw();
            if (raw.empty()) return 9;
            // A graph correction changes the pose, not the local scan grid.
            if (!native || !cache.shareTo(id, finalCache)) addLayer(finalCache, id, raw.data());
            auto aligned = util3d::transformLaserScan(raw, p);
            const auto & points = aligned.data();
            if (points.type()!=CV_32FC3 || !points.isContinuous()) return 10;
            for (int j=0; j<points.cols; ++j) {
                auto v = points.at<cv::Vec3f>(0,j);
                extent = std::max(extent, std::max(std::abs(v[0]), std::abs(v[1])));
            }
            rays << id << ' ' << points.cols << ' ' << p.x() << ' ' << p.y() << ' '
                 << p.z() << ' ' << p.theta() << '\n';
            out.write(reinterpret_cast<const char*>(points.data), points.total()*points.elemSize());
        }
        rays.close();
        out.close();
        // RTAB-Map subtracts a half-cell margin. An odd cell count puts the
        // exported origin exactly on the Nav2 global lattice without moving hits.
        if (!std::isfinite(extent) || extent>200) return 11;
        config["GridGlobal/MinSize"] = std::to_string((2*std::ceil(extent/.05)+5)*.05);
        OccupancyGrid output(&finalCache, config);
        fs::remove(dir/"grid.bin"); // Never mistake the last preview for the final graph.
        snapshot(output, poses, dir);
        if (!fs::exists(dir/"grid.bin")) return 13;
        log << "export " << poses.size() << ' ' << links.size() << std::endl;
    }
    slam.close();
    log << "closed" << std::endl;
}
