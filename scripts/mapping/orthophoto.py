"""Metric top-down projection of an OpenMVS textured OBJ in a Z-up frame.

PNG alpha marks valid texture. Height TIFF stores the first geometric hit
in metres, including untextured faces, and NaN where there was no surface.
The output origin is the lower left pixel edge, matching ROS map.yaml.
"""
import argparse
import json
from pathlib import Path

import cv2
import numpy as np
import open3d as o3d


def project(mesh, resolution, bounds, top):
    if not mesh.has_triangle_uvs() or not mesh.has_triangle_material_ids():
        raise ValueError("Expected an OBJ with UV coordinates and material assignments")
    left, bottom, right, upper = bounds
    width, height = np.ceil([(right-left)/resolution, (upper-bottom)/resolution]).astype(int)
    scene = o3d.t.geometry.RaycastingScene()
    # Keep face indices in OBJ order, including across material boundaries.
    scene.add_triangles(o3d.core.Tensor(np.asarray(mesh.vertices, dtype=np.float32)),
                        o3d.core.Tensor(np.asarray(mesh.triangles, dtype=np.uint32)))
    uv = np.asarray(mesh.triangle_uvs).reshape(-1, 3, 2)
    materials = np.asarray(mesh.triangle_material_ids)
    # OpenMVS collapses the UVs of unobserved triangles to a single texel.
    mapped = np.ptp(uv, axis=1).any(axis=1)
    texture_ids = np.unique(materials[mapped])
    if np.any((texture_ids < 0) | (texture_ids >= len(mesh.textures))):
        raise ValueError('Invalid material index or missing texture')
    textures = {i: np.asarray(mesh.textures[i]) for i in texture_ids}
    if not textures or any(t.ndim != 3 or t.shape[2] != 3 for t in textures.values()):
        raise ValueError("Missing RGB texture atlas")
    rgba = np.zeros((height, width, 4), np.uint8)
    z = np.full((height, width), np.nan, np.float32)
    for start in range(0, height, 128):
        tile = rgba[start:start+128]
        rays = np.zeros((*tile.shape[:2], 6), np.float32)
        rays[:, :, 0] = left + (np.arange(width) + .5)*resolution
        rays[:, :, 1] = bottom + (height-start-np.arange(len(tile))[:, None]-.5)*resolution
        rays[:, :, 2] = top
        rays[:, :, 5] = -1
        hit = scene.cast_rays(o3d.core.Tensor(rays))
        depth = hit['t_hit'].numpy()
        valid = np.isfinite(depth)
        z[start:start+len(tile)][valid] = top-depth[valid]
        ids = hit['primitive_ids'].numpy()
        valid[valid] = mapped[ids[valid]]
        rows, cols = np.nonzero(valid)
        faces = ids[valid]
        u, v = hit['primitive_uvs'].numpy()[valid].T
        weights = np.stack((1-u-v, u, v), axis=1)
        coord = np.einsum('ij,ijk->ik', weights, uv[faces])
        for index, atlas in textures.items():
            take = materials[faces] == index
            if not take.any():
                continue
            # Open3D loads OBJ textures bottom row first. Sample pixel centres.
            xy = coord[take]*atlas.shape[1::-1]-.5
            x, y = np.clip(xy, 0, np.array(atlas.shape[1::-1])-1).T
            i, j = x.astype(int), y.astype(int)
            ii, jj = np.minimum(i+1, atlas.shape[1]-1), np.minimum(j+1, atlas.shape[0]-1)
            dx, dy = (x-i)[:, None], (y-j)[:, None]
            a = (1-dx)*atlas[j, i] + dx*atlas[j, ii]
            b = (1-dx)*atlas[jj, i] + dx*atlas[jj, ii]
            tile[rows[take], cols[take], :3] = np.rint((1-dy)*a + dy*b)
            tile[rows[take], cols[take], 3] = 255
    return rgba, z


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mesh', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--resolution', type=float, required=True, help='metres per pixel')
    parser.add_argument('--bounds', type=float, nargs=4, metavar=('XMIN','YMIN','XMAX','YMAX'))
    parser.add_argument('--top', type=float, help='ray origin height in metres, below the ceiling')
    args = parser.parse_args()
    mesh = o3d.io.read_triangle_mesh(str(args.mesh))
    lo, hi = mesh.get_min_bound(), mesh.get_max_bound()
    bounds = args.bounds or [*lo[:2], *hi[:2]]
    top = hi[2]+args.resolution if args.top is None else args.top
    if not np.isfinite([*bounds,top,args.resolution]).all() or args.resolution <= 0 or any(
            a >= b for a,b in zip(bounds[:2],bounds[2:])):
        parser.error("Expected finite increasing bounds and positive resolution")
    rgba, z = project(mesh, args.resolution, bounds, top)
    if not rgba[..., 3].any():
        raise ValueError("No textured surface inside the requested volume")
    args.output.mkdir(exist_ok=True, parents=True)
    meta = dict(origin=[*bounds[:2], 0], resolution=args.resolution,
                width=rgba.shape[1], height=rgba.shape[0], top=top)
    for name, image in [('orthophoto.png', cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGRA)),
                        ('height.tif', z), ('coverage.png', rgba[..., 3])]:
        if not cv2.imwrite(str(args.output/name), image):
            raise OSError(name)
    (args.output/'metadata.json').write_text(json.dumps(meta, indent=2)+'\n', encoding='utf8')


if __name__ == '__main__':
    main()
