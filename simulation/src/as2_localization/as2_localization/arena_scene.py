"""Shared scene identity without a MuJoCo or ROS dependency."""
import hashlib

from shared.as2 import HEIGHT, LENGTH, MASS, WIDTH, SWEEP_RADIUS

# Axis-aligned extents in metres. The mapper and planner receive none of these boxes.
WALLS = [(-3.1, -3.2, 7.1, -3.), (-3.1, 3., 7.1, 3.2),
         (-3.2, -3.2, -3., 3.2), (7., -3.2, 7.2, 3.2),
         (1.68, -1.12, 2.95, .68), (3.56, .38, 4.23, 1.05),
         (-2.4, 1.18, -1.04, 1.92), (-2.35, -2.42, -1.65, -1.08),
         (5.85, 1.02, 7., 1.62), (5.93, -2.14, 7., -1.28)]
STEP = .005
SLIDE_GAIN = 260


def boxes(walls):
    return "".join(f'<geom type="box" pos="{(x+u)/2} {(y+v)/2} .55" '
                    f'size="{(u-x)/2} {(v-y)/2} .55"/>' for x, y, u, v in walls)


def scene(terrain=None, *, sweep=True):
    from .envelope import polygon_sim, sweep_box
    # Preserve nominal body inertia. Laser rays already exclude the entire base.
    guard = (f'<geom name="sweep" type="cylinder" size="{SWEEP_RADIUS} {HEIGHT/2}" mass="0"/>'
             if sweep else "")
    if sweep and polygon_sim():
        guard = sweep_box()
    return f"""<mujoco>
      <option timestep="{STEP}" integrator="implicitfast"/>
      <worldbody>
        {boxes(WALLS if terrain is None else terrain.boxes)}
        <body mocap="true" name="crate" pos="{'20 20' if terrain is None else '4000 4000'} .5">
          <geom type="box" size=".34 .34 .5"/>
        </body>
        <body name="base" pos="0 0 {HEIGHT/2}">
          <joint name="x" type="slide" axis="1 0 0"/>
          <joint name="y" type="slide" axis="0 1 0"/>
          <joint name="yaw" type="hinge" axis="0 0 1"/>
          <geom type="box" size="{LENGTH/2} {WIDTH/2} {HEIGHT/2}" mass="{MASS}"/>
          {guard}<site name="imu" size=".01"/>
        </body>
      </worldbody>
      <actuator>
        <velocity joint="x" kv="{SLIDE_GAIN}" forcerange="-60 60"/>
        <velocity joint="y" kv="{SLIDE_GAIN}" forcerange="-60 60"/>
        <velocity joint="yaw" kv="35" forcerange="-14 14"/>
      </actuator>
      <sensor><velocimeter site="imu"/><gyro site="imu"/><accelerometer site="imu"/></sensor>
    </mujoco>"""


# Map identity describes the unchanged room and scanner. The robot is excluded from scans.
SCENE = hashlib.sha256(scene(sweep=False).encode()).hexdigest()
