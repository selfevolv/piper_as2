"""Offline Office 1 RGB-D example for orthophoto.py (Open3D + OpenMVS).

In a dedicated working directory extract office1-color.zip and
office1-depth-clean.zip into office/ and save office1-traj.txt as traj.txt.
Source: https://github.com/isl-org/open3d_downloads/releases/tag/augmented-icl-nuim
Run python redwood_orthophoto.py PATH_TO_OPENMVS_BIN from that directory.
"""
import argparse
from pathlib import Path
import subprocess
import sys

import cv2
import numpy as np
import open3d as o3d
from scipy.spatial.transform import Rotation


def fuse():
    with open('traj.txt', encoding='ascii') as f:
        poses = np.array([line.split() for i, line in enumerate(f) if i % 5], float).reshape(-1, 4, 4)
    # Office 1 has Y up and floor at Y=3 m. Keep a right-handed Z-up map.
    world = np.array([[1,0,0,0], [0,0,-1,0], [0,1,0,-3], [0,0,0,1]])
    core = o3d.core
    intr = core.Tensor([[525.,0.,319.5], [0.,525.,239.5], [0.,0.,1.]], core.float64)
    volume = o3d.t.geometry.VoxelBlockGrid(
        ('tsdf', 'weight', 'color'), (core.float32, core.uint16, core.uint16),
        ((1,), (1,), (3,)), voxel_size=.015, block_resolution=16, block_count=8000)
    out = Path('sparse')
    out.mkdir(exist_ok=True)
    # COLMAP places its first pixel centre at (0.5, 0.5).
    (out/'cameras.txt').write_text('1 PINHOLE 640 480 525 525 320 240\n')
    (out/'points3D.txt').write_text('# No feature points required for a supplied mesh\n')
    with (out/'images.txt').open('w') as images:
        for i in range(0, len(poses), 10):
            name = f'{i:05d}'
            color = o3d.t.io.read_image(f'office/{name}.jpg')
            depth = o3d.t.io.read_image(f'office/{name}.png')
            view = np.linalg.inv(world @ poses[i])
            ext = core.Tensor(view)
            blocks = volume.compute_unique_block_coordinates(depth, intr, ext, 1000., 9., 4.)
            volume.integrate(blocks, depth, color, intr, ext, 1000., 9., 4.)
            if i % 20 == 0:
                q = Rotation.from_matrix(view[:3,:3]).as_quat(scalar_first=True)
                print(i+1, *q, *view[:3,3], 1, name+'.jpg', file=images)
                print(file=images)
    return volume.extract_triangle_mesh(2.).to_legacy(), volume.extract_point_cloud(2.).to_legacy()


def baseline(cloud):
    # Bin at the native voxel spacing. Centre the bins on the voxel lattice.
    x, y, z = np.asarray(cloud.points).T
    u = np.rint((x+3)/.015).astype(int)
    v = np.rint((3.81-y)/.015).astype(int)
    image = np.zeros((508, 380, 4), np.uint8)
    valid = (z < 2.1) & (u >= 0) & (u < 380) & (v >= 0) & (v < 508)
    idx = np.flatnonzero(valid)
    idx = idx[np.argsort(-z[idx])]
    _, first = np.unique(v[idx]*380 + u[idx], return_index=True)
    idx = idx[first]
    image[v[idx], u[idx], :3] = np.rint(np.clip(np.asarray(cloud.colors)[idx, ::-1], 0, 1)*255)
    image[v[idx], u[idx], 3] = 255
    if not cv2.imwrite('baseline.png', image):
        raise OSError('baseline.png')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bin', type=Path)
    parser.add_argument('--dense', action='store_true',
                        help='keep the full mesh and disable texture sharpening')
    args = parser.parse_args()
    mesh, cloud = fuse()
    baseline(cloud)
    mesh.remove_vertices_by_mask(np.asarray(mesh.vertices)[:,2] > 2.1)
    if not args.dense:
        ids, counts, _ = mesh.cluster_connected_triangles()
        mesh.remove_triangles_by_mask(np.asarray(counts)[ids] < 40)
        mesh.remove_unreferenced_vertices()
        mesh = mesh.simplify_quadric_decimation(115000)
        mesh.remove_degenerate_triangles().remove_duplicated_triangles()
        mesh.remove_non_manifold_edges().remove_unreferenced_vertices()
    if not o3d.io.write_triangle_mesh('surface.ply', mesh, write_vertex_normals=False, write_vertex_colors=False):
        raise OSError('surface.ply')
    subprocess.run([args.bin/'InterfaceCOLMAP', '-i', '.', '-o', 'office.mvs',
                    '--image-folder', 'office', '--no-points', '1'], check=True)
    # Windows OpenMVS 2.4.0 fails during global leveling and its built-in
    # orthomap pass on this scene. Keep the texture atlas and raycast it.
    name = 'dense' if args.dense else 'office'
    extra = ['--sharpness-weight', '0'] if args.dense else []
    subprocess.run([args.bin/'TextureMesh', '-i', 'office.mvs', '-m', 'surface.ply',
                    '-o', name+'.obj', '--export-type', 'obj', '--max-threads', '4',
                    '--global-seam-leveling', '0', '--local-seam-leveling', '0', *extra], check=True)
    subprocess.run([sys.executable, Path(__file__).with_name('orthophoto.py'), name+'.obj',
                    name+'-map', '--resolution', '0.005', '--bounds', '-3', '-3.81', '2.7', '3.81'], check=True)


if __name__ == '__main__':
    main()
