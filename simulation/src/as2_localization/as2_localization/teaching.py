"""Time-stamped FAST-LIO poses for a reusable, map-bound reference path."""
import math


class Teaching:
    def __init__(self):
        self.samples = []
        self.keys = []
        self.stops = {}

    def observe(self, stamp_ns, world):
        r = world[:3, :3]
        pose = [*map(float, world[:3, 3]), math.atan2(r[2, 1], r[2, 2]),
                math.atan2(-r[2, 0], math.hypot(r[2, 1], r[2, 2])), math.atan2(r[1, 0], r[0, 0])]
        if not self.samples:
            self.first = stamp_ns
        row = [(stamp_ns-self.first)/1e9, *pose]
        if self.keys:
            last = self.samples[self.keys[-1]]
            if math.dist(row[1:4], last[1:4]) >= .25 or abs(math.remainder(row[6]-last[6], math.tau)) >= .35:
                self.keys.append(len(self.samples))
        else:
            self.keys.append(0)
        self.samples.append(row)

    def mark(self, seconds):
        if not self.samples or not math.isfinite(seconds) or seconds < 0:
            raise ValueError("等待有效定位并填写非负停留时间")
        i = len(self.samples)-1
        self.stops[i] = seconds
        if i != self.keys[-1]:
            self.keys.append(i)

    def export(self, digest):
        if len(self.samples) < 2:
            raise ValueError("没有示教轨迹")
        keys = sorted(set(self.keys+[len(self.samples)-1]))
        return dict(map=digest, frame="map", columns=["s","x","y","z","roll","pitch","yaw"],
                    samples=self.samples, keys=keys, stops=self.stops)


def advance(route, index, end, pos, travel):
    """Match detours within a leg without skipping stops or folded paths."""
    # Taught routes use XYZ relative to the first sensor pose. Planar
    # previews supply just XY, never heading as a height coordinate.
    dims = len(pos)
    arc = 0.
    for j in range(index, end+1):
        if j > index:
            arc += math.dist(route[j-1][:3], route[j][:3])
            if arc > travel+.25:
                break
        if math.dist(pos, route[j][:dims]) < .25:
            while j < end and math.dist(pos, route[j][:dims]) < .25:
                j += 1
            return j
    return index
