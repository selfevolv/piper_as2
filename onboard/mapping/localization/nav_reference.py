"""Freeze measured gravity alignment, using the existing FAST-LIO adapter math.

No robot base frame or physical mounting is assumed. The existing estimator owns
camera_init→body; this node only attaches its gravity-leveled reference.
"""
import math
import numpy as np

if __package__:
    from shared.scan_projection import gravity_frame
else:  # Standalone navigation bundle
    from scan_projection import gravity_frame


def quaternion(rotation):
    """Convert a proper rotation matrix to ROS xyzw without a dynamics dependency."""
    r = np.asarray(rotation)[:3,:3]
    trace = np.trace(r)
    if trace > 0:
        scale = math.sqrt(trace+1.)*2
        q = np.array([(r[2,1]-r[1,2])/scale,(r[0,2]-r[2,0])/scale,
                      (r[1,0]-r[0,1])/scale,.25*scale])
    else:
        i = int(np.argmax(np.diag(r)));j=(i+1)%3;k=(j+1)%3
        scale = math.sqrt(1.+r[i,i]-r[j,j]-r[k,k])*2
        q = np.empty(4)
        q[i] = .25*scale
        q[j] = (r[j,i]+r[i,j])/scale
        q[k] = (r[k,i]+r[i,k])/scale
        q[3] = (r[k,j]-r[j,k])/scale
    return q/np.linalg.norm(q)


class Reference:
    def __init__(self):
        self.acceleration = np.zeros(3)
        self.scatter = 0.
        self.gyro_energy = 0.
        self.invalid = 0
        self.last_stamp = None
        self.contiguous = True
        self.samples = 0
        self.matrix = None

    def imu(self, acceleration, gyro=None, stamp=None):
        if self.matrix is not None:
            return
        if stamp is None or (self.last_stamp is not None and not 0 < stamp-self.last_stamp < .01):
            self.contiguous = False
        self.last_stamp = stamp
        if not np.isfinite(acceleration).all() or not np.any(acceleration):
            self.invalid += 1
            return
        if gyro is None or not np.isfinite(gyro).all():
            self.gyro_energy = math.nan
        else:
            self.gyro_energy += np.dot(gyro, gyro)
        # Vector Welford update. Keep the same arithmetic mean without retaining IMU history.
        self.samples += 1
        delta = acceleration - self.acceleration
        self.acceleration += delta / self.samples
        self.scatter += np.dot(delta, acceleration - self.acceleration)

    def quality(self):
        n = self.samples
        acc = math.sqrt(max(0., self.scatter)/n) if n else None
        gyro = math.sqrt(self.gyro_energy/n) if n and math.isfinite(self.gyro_energy) else None
        # Observational only. These JT128 startup statistics never gate navigation.
        quiet = (n >= 100 and not self.invalid and self.contiguous and gyro is not None
                 and gyro < .01 and acc < .06 and abs(np.linalg.norm(self.acceleration)-9.80665) < .2)
        return dict(samples=n, invalid=self.invalid, acceleration_rms=acc,
                    gyro_rms=gyro, quiet=bool(quiet))

    def freeze(self):
        if self.matrix is not None:return self.matrix
        if not self.samples:return None
        if not np.linalg.norm(self.acceleration[1:]):
            return None  # No heading-preserving frame for a zero or X-parallel mean.
        frame = gravity_frame(self.acceleration)
        if not np.isfinite(frame).all():
            raise ValueError('Measured gravity cannot define the level reference')
        self.matrix = frame
        return frame


def serve():
    import rclpy
    from rclpy.qos import QoSProfile,DurabilityPolicy,qos_profile_sensor_data
    from geometry_msgs.msg import TransformStamped
    from sensor_msgs.msg import Imu
    from nav_msgs.msg import Odometry
    from std_msgs.msg import Float64MultiArray
    from tf2_ros import StaticTransformBroadcaster
    rclpy.init();node=rclpy.create_node('as2_nav_gravity_reference')
    reference=Reference()
    check=Reference()
    broadcaster=StaticTransformBroadcaster(node)
    output=node.create_publisher(Float64MultiArray,'/as2_nav/leveling',
        QoSProfile(depth=1,durability=DurabilityPolicy.TRANSIENT_LOCAL))
    def imu(msg):
        if reference.matrix is not None and check.samples >= 100:
            return
        v,w=msg.linear_acceleration,msg.angular_velocity
        stamp=msg.header.stamp
        sample=(np.array([v.x,v.y,v.z]), (w.x,w.y,w.z), stamp.sec+stamp.nanosec*1e-9)
        reference.imu(*sample)
        if check.samples < 100:
            check.imu(*sample)
            if check.samples == 100:
                check.freeze()
                node.get_logger().info(f'JT128 startup check: {check.quality()}')
                compare()

    def compare():
        if check.matrix is not None and reference.matrix is not None and check.quality()['quiet']:
            a,b=reference.matrix[2,:3],check.matrix[2,:3]
            delta=math.degrees(math.atan2(np.linalg.norm(np.cross(a,b)),a@b))
            node.get_logger().info(f'Gravity reference vs first 100 IMU samples: {delta:.4f} deg')

    def odometry(msg):
        if reference.matrix is not None:return
        if msg.header.frame_id.lstrip('/') != 'camera_init' or msg.child_frame_id.lstrip('/') != 'body':return
        frame=reference.freeze()
        if frame is None:return
        node.get_logger().info(f'Gravity reference (m/s², rad/s): {reference.quality()} up={frame[2,:3]}')
        compare()
        t=TransformStamped();t.header.stamp=msg.header.stamp
        t.header.frame_id,t.child_frame_id='lidar_odom','camera_init'
        q=quaternion(frame)
        t.transform.rotation.x,t.transform.rotation.y,t.transform.rotation.z,t.transform.rotation.w=map(float,q)
        broadcaster.sendTransform(t)
        output.publish(Float64MultiArray(data=frame.reshape(-1).tolist()))
    _subs=[node.create_subscription(Imu,'/as2_nav/lidar_imu',imu,qos_profile_sensor_data),
          node.create_subscription(Odometry,'/Odometry',odometry,qos_profile_sensor_data)]
    try:rclpy.spin(node)
    finally:node.destroy_node();rclpy.shutdown()


if __name__=='__main__':serve()
