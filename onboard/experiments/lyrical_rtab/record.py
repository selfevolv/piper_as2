"""Write standard rosbag2 SQLite v3 from the isolated JT128 outputs without reserialization."""
from contextlib import closing
from pathlib import Path
import os
import signal
import sqlite3
import subprocess
import sys
import time

import rclpy
from rclpy.qos import QoSProfile, ReliabilityPolicy
from rclpy.signals import SignalHandlerOptions
from sensor_msgs.msg import Imu, PointCloud2
import yaml

from profile_as2 import TOPICS


def capture(folder):
    if os.environ['ROS_DOMAIN_ID'] != '193':
        raise RuntimeError('capture must use private domain 193')
    folder.mkdir()
    path = folder / (folder.name + '_0.db3')
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE topics(id INTEGER PRIMARY KEY,name TEXT NOT NULL,type TEXT NOT NULL,
                                serialization_format TEXT NOT NULL,offered_qos_profiles TEXT NOT NULL);
            CREATE TABLE messages(id INTEGER PRIMARY KEY,topic_id INTEGER NOT NULL,
                                  timestamp INTEGER NOT NULL,data BLOB NOT NULL);
            CREATE INDEX timestamp_idx ON messages(timestamp);
        """)
        entries = []
        for i, (topic, kind) in enumerate(zip(TOPICS, ('PointCloud2','Imu')), 1):
            meta = dict(name=topic, type='sensor_msgs/msg/'+kind, serialization_format='cdr',
                        offered_qos_profiles='')
            db.execute('INSERT INTO topics VALUES(?,?,?,?,?)', (i,*meta.values()))
            entries.append(dict(topic_metadata=meta,message_count=0))
        db.commit()
        active = True
        def stop(*_):
            nonlocal active
            active = False
        signal.signal(signal.SIGINT, stop)
        signal.signal(signal.SIGTERM, stop)
        rclpy.init(args=[],signal_handler_options=SignalHandlerOptions.NO)
        node = rclpy.create_node('as2_recorder',enable_rosout=False,start_parameter_services=False)
        def write(idx, data):
            db.execute('INSERT INTO messages(topic_id,timestamp,data) VALUES(?,?,?)',
                       (idx,time.time_ns(),data))
            entries[idx-1]['message_count'] += 1
            if idx==1:
                db.commit()
        for idx, (topic, kind) in enumerate(zip(('/as2_nav/lidar_points','/as2_nav/lidar_imu'),
                                                (PointCloud2,Imu)),1):
            node.create_subscription(kind,topic,lambda raw,i=idx:write(i,raw),
                QoSProfile(depth=256,reliability=ReliabilityPolicy.BEST_EFFORT),raw=True)
        source = Path(os.environ['AS2_HOME'])/'navigation-current/nav_jt128.py'
        proc = subprocess.Popen([sys.executable,'-Bu',source])
        try:
            while active:
                if proc.poll() is not None:
                    raise RuntimeError('JT128 source exited')
                rclpy.spin_once(node,timeout_sec=.1)
        finally:
            proc.terminate()
            proc.wait(timeout=5)
            node.destroy_node()
            rclpy.shutdown()
            db.commit()
        first,last,total = db.execute('SELECT min(timestamp),max(timestamp),count(*) FROM messages').fetchone()
        if not total:
            raise ValueError('no JT128 data received')
        metadata(path, first, last, total, entries)
        print('recorded',entries,flush=True)


def metadata(path, first, last, total, entries):
    info = dict(version=3,storage_identifier='sqlite3',relative_file_paths=[path.name],
                duration=dict(nanoseconds=last-first),starting_time=dict(nanoseconds_since_epoch=first),
                message_count=total,topics_with_message_count=entries,
                compression_format='',compression_mode='')
    (path.parent/'metadata.yaml').write_text(yaml.safe_dump(dict(rosbag2_bagfile_information=info)))


if __name__ == '__main__':
    capture(Path(sys.argv[1]))
