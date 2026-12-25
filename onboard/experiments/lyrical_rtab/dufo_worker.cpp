#include <cstdio>
#include <vector>
#include <iostream>
#include <ufo/map/integration/integration.hpp>
#include <ufo/map/ufomap.hpp>

// Local binary pipe: command, count, XYZ origin, packed XYZ float32 samples.
int main() {
    using Map = ufo::Map<ufo::MapType::SEEN_FREE | ufo::MapType::REFLECTION | ufo::MapType::LABEL>;
    Map map(.05, 17);
    ufo::IntegrationParams params;
    params.parallel = false;
    params.inflate_unknown = 1;
    params.inflate_unknown_compensation = true;
    params.inflate_hits_dist = .05f;
    uint32_t header[2];
    while (std::fread(header, sizeof(header), 1, stdin)) {
        float origin[3];
        if (!std::fread(origin, sizeof(origin), 1, stdin)) return 1;
        std::vector<float> data(3ull * header[1]);
        if (std::fread(data.data(), sizeof(float), data.size(), stdin) != data.size()) return 1;
        if (header[0] == 1) {
            ufo::PointCloudColor cloud;
            for (size_t i=0; i<data.size(); i+=3)
                cloud.emplace_back(ufo::Point(data[i],data[i+1],data[i+2]),ufo::Color(255,255,255));
            ufo::insertPointCloud(map,cloud,ufo::Point(origin[0],origin[1],origin[2]),params,false);
        } else if (header[0] == 2) {
            map.propagateModified();
        } else if (header[0] == 3) {
            std::vector<unsigned char> labels(header[1]);
            for (size_t i=0; i<data.size(); i+=3)
                labels[i/3]=map.seenFree(ufo::Point(data[i],data[i+1],data[i+2]));
            if (std::fwrite(labels.data(),1,labels.size(),stdout)!=labels.size()) return 1;
        } else return 1;
        std::fflush(stdout);
    }
}
