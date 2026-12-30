"""One camera and JT128 convention for live input and Noetic replay."""
import numpy as np


def parameters(camera):
    # visual_survey retains K after rectification. FAST-LIVO2 takes optical_from_lidar.
    optical = np.linalg.inv(camera.mount)
    fx, fy, cx, cy = map(float, camera.doc["intrinsics"])
    w, h = camera.doc["size"]
    return dict(
        laserMapping=dict(cam_model="Pinhole", cam_width=w, cam_height=h, scale=1.0,
                          cam_fx=fx, cam_fy=fy, cam_cx=cx, cam_cy=cy,
                          cam_d0=0., cam_d1=0., cam_d2=0., cam_d3=0.),
        extrin_calib=dict(extrinsic_T=[0.] * 3, extrinsic_R=np.eye(3).ravel().tolist(),
                          Rcl=optical[:3, :3].ravel().tolist(), Pcl=optical[:3, 3].tolist()),
        preprocess=dict(lidar_type=6, scan_line=128, blind=0.08),
        time_offset=dict(img_time_offset=0.0))
