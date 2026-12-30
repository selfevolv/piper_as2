"""Pack native FAST-LIVO2 /cloud_registered messages for the capture viewer."""
import argparse
import json
from pathlib import Path
import struct

import numpy as np
from rosbags.rosbag1 import Reader
from rosbags.typesys import Stores, get_typestore


def pack(msg):
    fields = {f.name: f for f in msg.fields}
    if msg.header.frame_id != 'camera_init' or msg.is_bigendian or not msg.width or not msg.height:
        raise ValueError('Expected nonempty little-endian camera_init cloud')
    for name in ('x', 'y', 'z', 'rgb'):
        f = fields[name]
        if f.count != 1 or f.datatype != 7 or f.offset + 4 > msg.point_step:
            raise ValueError(f'Unexpected PointCloud2 {name} field')
    if msg.row_step < msg.width * msg.point_step or len(msg.data) != msg.height * msg.row_step:
        raise ValueError('Invalid PointCloud2 strides')
    data = np.ndarray((msg.height, msg.width, msg.point_step), 'u1', msg.data,
                      strides=(msg.row_step, msg.point_step, 1))
    # Preserve the original float bits. PCL's packed rgb is B,G,R,padding in memory.
    out = np.empty((msg.height, msg.width, 15), 'u1')
    for i, axis in enumerate('xyz'):
        j = fields[axis].offset
        out[:, :, i*4:i*4+4] = data[:, :, j:j+4]
    j = fields['rgb'].offset
    out[:, :, 12:] = data[:, :, j:j+3][:, :, ::-1]
    return out


def export(folder, output):
    result = folder / 'result'
    if not (result / 'complete').exists():
        raise ValueError('Replay has not completed')
    source = json.loads((folder / 'source.json').read_bytes())
    camera = source['calibration']
    with (result / 'poses.txt').open() as poses:
        states = {int(t): list(map(float, pose)) for t, *pose, _ in map(str.split, poses)}
    store = get_typestore(Stores.ROS1_NOETIC)
    with Reader(result / 'rgb.bag') as bag:
        if set(bag.topics) != {'/cloud_registered'} or not bag.message_count:
            raise ValueError('Missing FAST-LIVO2 color stream')
        header = dict(format='AS2-XYZRGB-1', recording=source['recording'], frames=bag.message_count,
                      duration=(bag.end_time - 1 - bag.start_time) / 1e9,
                      bodyFromOptical=camera['body_from_optical'], size=camera['size'],
                      intrinsics=camera['intrinsics'], firstPose=states[bag.start_time])
        last = points = 0
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open('xb') as dst:
            dst.write(json.dumps(header).encode() + b'\n')
            for conn, stamp, data in bag.messages():
                if stamp not in states or stamp <= last or conn.msgtype != 'sensor_msgs/msg/PointCloud2':
                    raise ValueError('RGB exposure does not match a VIO pose')
                last = stamp
                frame = pack(store.deserialize_ros1(data, conn.msgtype))
                count = frame.size // 15
                dst.write(struct.pack('<QI', stamp, count))
                dst.write(frame)
                points += count
        print(bag.message_count, 'frames,', points, 'points,', (last - bag.start_time) / 1e9, 'seconds')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    export(**vars(parser.parse_args()))
