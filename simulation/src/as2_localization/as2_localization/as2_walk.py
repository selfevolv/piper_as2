"""Offline AS2 normal-walk inference for MuJoCo. No DDS or hardware API."""
from collections import deque
import hashlib
import io
import zipfile

import numpy as np


PACK_SHA = "2c42c35c847aa7cdcf7e9111a9b1183cf9f2b1c9b07dd565eebcdb99fa7e003e"


class Walk:
    """Observation layout from legion1581/unitree-mujoco-web, as2_fw.ts."""

    def __init__(self, path):
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != PACK_SHA:
            raise ValueError("Expected verified AS2 normal_walk_3_normal_walk.zip")
        import onnxruntime as ort
        import yaml
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            config = yaml.safe_load(z.read("config.yaml"))
            policy = z.read("checkpoints/3_normal_walk.onnx")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = opts.inter_op_num_threads = 1
        self.net = ort.InferenceSession(policy, opts, providers=["CPUExecutionProvider"])
        inp, = self.net.get_inputs()
        out, = self.net.get_outputs()
        if inp.shape != [1, 303] or out.shape != [1, 12]:
            raise ValueError("Unexpected AS2 network dimensions")
        self.input = inp.name
        self.dt = config["control"]["step_dt"]
        self.physics_dt = config["control"]["sim_dt"]
        self.cfg = config["as2"]
        self.base = b = self.cfg["base"]
        self.walk = self.cfg["cfg"]["normal_walk"]
        self.rest = np.array(b["default_angle"])
        self.kp = np.tile([b["kp"], b["kp"], b["kp_calf"]], 4)
        self.kd = np.tile([b["kd"], b["kd"], b["kd_calf"]], 4)

    def reset(self, model):
        joints = [model.joint(f"{leg}_{axis}_joint").id for leg in ("FL", "FR", "RL", "RR")
                  for axis in ("hip", "thigh", "calf")]
        self.q = model.jnt_qposadr[joints]
        self.v = model.jnt_dofadr[joints]
        self.motor = np.array([list(model.actuator_trnid[:, 0]).index(j) for j in joints])
        self.limit = np.array(self.cfg["state_checker"]["torque_limit"])[self.motor]
        self.stride = round(self.dt/model.opt.timestep)
        if self.stride < 1 or not np.isclose(self.stride*model.opt.timestep, self.dt):
            raise ValueError("Policy period must contain an integer number of physics steps")
        self.last = np.zeros(12)
        self.history = deque(maxlen=self.base["buffer_size"])
        self.command = np.zeros(3)
        self.tick = 0

    def advance(self, model, data, command, period=.1):
        """Hold a body twist for one simulated navigation interval, without moving the root."""
        import mujoco as mj
        count = round(period/model.opt.timestep)
        if count <= 0 or count % self.stride or not np.isclose(count*model.opt.timestep, period):
            raise ValueError("Interval must contain whole control periods")
        if self.tick % self.stride:
            raise ValueError("Command must start on a policy tick")
        for _ in range(count):
            if self.tick % self.stride == 0:
                mj.mj_forward(model, data)
            self.control(data, command)
            mj.mj_step(model, data)
            if data.warning.number.any() or not np.isfinite(data.qpos).all():
                raise RuntimeError("Invalid AS2 simulation step")
        mj.mj_forward(model, data)

    def control(self, data, velocity):
        q, dq = data.qpos[self.q], data.qvel[self.v]
        if self.tick % self.stride == 0:
            b, w = self.base, self.walk
            # Simulated attitude sensor wxyz, projected world down in body axes.
            a, x, y, z = data.sensor("imu_quat").data
            down = [2*(a*y-x*z), -2*(y*z+a*x), 2*(x*x+y*y)-1]
            frame = np.concatenate((data.sensor("imu_gyro").data*b["obs_ang_vel_scale"], down,
                                    (q-self.rest)*b["obs_joint_pos_scale"],
                                    dq*b["obs_joint_vel_scale"], self.last))
            cap = b["clip_obs"]
            frame = np.clip(frame, -cap, cap)
            if not self.history:
                self.history.extend([frame]*self.history.maxlen)
            moving = np.linalg.norm(self.command) > self.cfg["state_checker"]["gait_threshold_vel"]
            freq = w["gait_freq_high"]
            phase = ((self.tick//self.stride+1)*self.dt*freq) % 1
            other = (phase+.5) % 1
            clocks = [phase, other, other, phase] if moving else [.75]*4
            height = w["foot_height"]*w["obs_foot_height_scale"] if moving else 0.
            # Velocity input is already in m/s and rad/s, not joystick axes.
            bounds = [w[k][1] for k in ("vx_limit", "vy_limit", "vyaw_limit")]
            if not np.isfinite(velocity).all() or np.any(np.abs(velocity) > bounds):
                raise ValueError("Invalid walk command")
            self.command += (velocity-self.command)*w["vel_filter"]
            cmd = self.command*[b["obs_lin_vel_scale"], b["obs_lin_vel_scale"], b["obs_ang_vel_scale"]]
            obs = np.concatenate((frame, clocks, [freq, height], cmd, *self.history))
            result, = self.net.run(None, {self.input: np.clip(obs, -cap, cap).astype("f")[None]})
            if not np.isfinite(result).all():
                raise ValueError("Non-finite AS2 action")
            self.history.append(frame)
            self.last = np.clip(result[0], -b["clip_act"], b["clip_act"])
            target = self.rest + self.last*b["action_scale"]
            center = q+self.kd*dq/self.kp
            self.target = np.clip(target, center-self.limit/self.kp, center+self.limit/self.kp)
        data.ctrl[self.motor] = self.kp*(self.target-q)-self.kd*dq
        self.tick += 1
