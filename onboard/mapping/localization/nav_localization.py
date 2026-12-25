"""Measured scan-to-map localization using the existing project Locator."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
from pathlib import Path
import numpy as np


def planar(x,y,a):
    c,s=math.cos(a),math.sin(a)
    out=np.eye(4);out[:2,:2]=[[c,-s],[s,c]];out[:2,3]=[x,y]
    return out


def xya(matrix):
    return [float(matrix[0,3]),float(matrix[1,3]),math.atan2(matrix[1,0],matrix[0,0])]


def matching_map(points, metadata):
    """Normalize only the working cloud, preserving its ground-frame export."""
    result=np.array(points,dtype=np.float32,copy=True)
    if metadata.get('heightFrame')=='ground':
        height=metadata.get('lidarHeight')
        if not isinstance(height,(int,float)) or not math.isfinite(height):
            raise ValueError('Ground-frame map requires its recorded lidarHeight')
        result[:,2]-=height
    return result


def registration_min_z(metadata, nominal_height):
    # lio_bridge source parity: HEIGHT/2 - .16 - map_height. Ground exports
    # use a working cloud translated down by their explicit measured height.
    map_height=metadata['lidarHeight'] if metadata.get('heightFrame')=='ground' else nominal_height/2
    return nominal_height/2-.16-map_height


def aligned_cloud(frames, flat, use_odom_height):
    """Express each synchronized body cloud in the newest level sensor frame."""
    anchor = flat.copy()
    if not use_odom_height:
        anchor[2, 3] = frames[-1][0][2, 3]
    inverse = np.linalg.inv(anchor)
    cloud = np.empty((sum(len(points) for _, points in frames), 3), np.float32)
    offset = 0
    for pose, points in frames:
        relative = (inverse @ pose).astype(np.float32)
        block = cloud[offset:offset+len(points)]
        np.matmul(points, relative[:3, :3].T, out=block)
        block += relative[:3, 3]
        offset += len(points)
    return cloud


def startup_seed(folder, release):
    """Consume an operator-confirmed, stationary sensor prior for one map load."""
    import time
    path = Path('/run/user') / str(os.getuid()) / f'{release}-{folder.name}.sensor-seed'
    try:
        packet = path.read_bytes()
    except FileNotFoundError:
        return None
    path.unlink()
    data = json.loads(packet)
    if not 0 <= time.monotonic() - data['created'] <= 60:
        return None
    pose = data['sensorPose']
    if np.shape(pose) != (3,) or not np.isfinite(pose).all():
        raise ValueError('Invalid GICP startup prior')
    return pose


class Registration:
    """Keep scan assembly and registration off the ROS callback thread."""
    def __init__(self, locator, metadata, *, global_frames=1, startup_prior=None):
        self.startup_prior = startup_prior
        self.locator=locator
        self.metadata=metadata
        self.iteration=self.matched=0
        self.correction=None
        self.request_id=None
        self.frames=deque(maxlen=global_frames)
        self.global_result=None
        self.future=None
        self.pool=ThreadPoolExecutor(max_workers=1)
        self.raw=np.eye(4)
        self.error=''
        self.relative=metadata.get('heightFrame')=='lio_origin'
        self.ground=metadata.get('heightFrame')=='ground'
        self.height=metadata.get('lidarHeight') if self.ground else 0.
        if self.ground and (not isinstance(self.height,(int,float)) or not math.isfinite(self.height)):
            raise ValueError('Ground-frame map requires its recorded lidarHeight')

    def relocalize(self, request_id):
        # Drop the outstanding result, even if native registration is already
        # running. The single worker serializes it with the new global solve.
        if self.future is not None:
            self.future.cancel()
            self.future=None
        self.correction=None
        self.startup_prior = None
        self.request_id=request_id
        self.frames.clear()
        self.global_result=None
        self.iteration=self.matched=0
        self.error=''

    def poll(self):
        if self.future is None or not self.future.done():return
        future,self.future=self.future,None
        try:
            iteration,flat,match,global_result=future.result()
            if global_result is not None:
                self.global_result=global_result
            if match is None:
                if self.correction is not None and self.iteration-self.matched>20:
                    self.correction=None
            else:
                self.correction=planar(*match)@np.linalg.inv(flat)
                self.matched=iteration
            self.error=''
        except Exception as exc:
            self.error=str(exc)
            if self.correction is not None and self.iteration-self.matched>20:
                self.correction=None

    def observe(self, raw, points):
        self.iteration+=1
        self.raw=np.array(raw,copy=True)
        self.frames.append((self.raw,np.array(points,dtype=np.float32,copy=True)))
        self.poll()
        if self.future is not None:return
        if self.correction is not None and self.matched>=self.iteration-self.iteration%5:return
        if self.correction is None:
            if len(self.frames)<self.frames.maxlen:return
            if (self.iteration-self.frames.maxlen)%15:return
        flat=planar(*xya(raw))
        prior=xya(self.correction@flat) if self.correction is not None else None
        frames=tuple(self.frames) if prior is None else (self.frames[-1],)
        if prior is None:
            prior, self.startup_prior = self.startup_prior, None
        iteration=self.iteration
        def solve():
            level=aligned_cloud(frames,flat,self.relative or self.ground)
            match=self.locator.locate(level,prior,dense=prior is None)
            summary=None
            if prior is None:
                summary=dict(search="FFT",frames=len(frames),iteration=iteration,score=self.locator.score,
                             alternative=self.locator.alternative)
            return iteration,flat,match,summary
        self.future=self.pool.submit(solve)

    def map_from_lidar(self):
        if self.correction is None:return None
        transform=self.correction.copy()
        if self.ground:transform[2,3]=self.height
        return transform

    def close(self):self.pool.shutdown(wait=True,cancel_futures=True)


def serve():
    import rclpy
    from rclpy.time import Time
    from rclpy.executors import ExternalShutdownException
    from rclpy.qos import qos_profile_sensor_data
    from nav_msgs.msg import Odometry
    from sensor_msgs.msg import PointCloud2
    from sensor_msgs_py.point_cloud2 import read_points_numpy
    from std_msgs.msg import String
    from geometry_msgs.msg import TransformStamped
    from tf2_ros import Buffer,TransformListener,TransformBroadcaster
    from message_filters import Subscriber,TimeSynchronizer
    from nav_sensors import rigid
    from pcd import xyz
    from nav_gicp import GlobalLocator
    from as2 import HEIGHT
    folder=Path(os.environ['AS2_NAV_MAP_FOLDER'])
    metadata=json.loads((folder/'metadata.json').read_bytes())
    registration=metadata.get('registration') or metadata.get('grid') or metadata.get('info') or {}
    engine=Registration(GlobalLocator(matching_map(xyz(folder/'map.pcd'),registration),
                                min_z=registration_min_z(registration,HEIGHT)),registration,
                        global_frames=10, startup_prior=startup_seed(folder, Path(__file__).resolve().parent.name))
    map_id=folder.name
    rclpy.init();node=rclpy.create_node('as2_nav_localization')
    buffer=Buffer();_listener=TransformListener(buffer,node);broadcaster=TransformBroadcaster(node)
    status=node.create_publisher(String,'/as2_nav/localization',10)
    def relocalize(msg):
        target, _, request_id = msg.data.partition('/')
        if target == map_id and request_id and request_id != engine.request_id:
            engine.relocalize(request_id)
    node.create_subscription(String,'/as2_nav/relocalize',relocalize,1)
    def matrix(tf):
        p,q=tf.transform.translation,tf.transform.rotation
        return rigid([p.x,p.y,p.z,q.x,q.y,q.z,q.w])
    from nav_deskew import factory_mode
    factory = factory_mode()
    parent = 'lidar_odom' if factory else 'camera_init'
    odom_topic = '/as2_nav/deskew_pose' if factory else '/Odometry'
    cloud_topic = '/as2_nav/deskew_body' if factory else '/cloud_registered_body'

    def pair(odom,cloud):
        if (odom.header.frame_id.lstrip('/'),odom.child_frame_id.lstrip('/'),cloud.header.frame_id.lstrip('/'))!=(parent,'body','body'):
            engine.error='Unexpected navigation odometry/cloud frames';return
        p,q=odom.pose.pose.position,odom.pose.pose.orientation
        points=read_points_numpy(cloud,field_names=('x','y','z'),skip_nans=False)
        if not len(points) or not np.isfinite(points).all():
            engine.error='Invalid measured deskewed cloud';return
        try:
            level_from_camera=matrix(buffer.lookup_transform('lidar_odom',parent,Time()))
        except Exception as exc:
            engine.error='Waiting for measured gravity frame: '+str(exc)
            return
        engine.observe(level_from_camera@rigid([p.x,p.y,p.z,q.x,q.y,q.z,q.w]),points)
    odom=Subscriber(node,Odometry,odom_topic,qos_profile=qos_profile_sensor_data)
    cloud=Subscriber(node,PointCloud2,cloud_topic,qos_profile=qos_profile_sensor_data)
    synchronizer=TimeSynchronizer([odom,cloud],10);synchronizer.registerCallback(pair)
    def report():
        engine.poll()
        data=dict(mapId=map_id,processId=os.getpid(),odometry='robot_pose' if factory else 'fastlio',localized=False,pose=None,sensorPose=None,score=engine.locator.score,
                  alternative=engine.locator.alternative,alternativePose=engine.locator.alternative_pose,
                  error=engine.error,scans=engine.iteration,matched=engine.matched,
                  relocalizationId=engine.request_id,globalMatch=engine.global_result,tracking='GICP')
        if engine.correction is not None:
            map_from_lidar=engine.map_from_lidar()
            sensor=map_from_lidar@engine.raw
            data['sensorPose']=xya(sensor)
            data['sensorXYZ']=sensor[:3,3].tolist()
            try:
                reference=matrix(buffer.lookup_transform('odom','lidar_odom',Time()))
                transform=map_from_lidar@np.linalg.inv(reference)
                base=matrix(buffer.lookup_transform('odom','base_footprint',Time()))
                data.update(localized=True,pose=xya(transform@base))
                t=TransformStamped();t.header.stamp=node.get_clock().now().to_msg()
                t.header.frame_id,t.child_frame_id='map','odom'
                t.transform.translation.x,t.transform.translation.y,t.transform.translation.z=map(float,transform[:3,3])
                a=xya(transform)[2];t.transform.rotation.z,t.transform.rotation.w=math.sin(a/2),math.cos(a/2)
                broadcaster.sendTransform(t)
            except Exception as exc:
                data['error']='Waiting for calibrated sensor frames: '+str(exc)
        status.publish(String(data=json.dumps(data,allow_nan=False)))
    _timer=node.create_timer(.1,report)
    try:rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        engine.close()
        node.destroy_node()
        rclpy.try_shutdown()


if __name__=='__main__':serve()
