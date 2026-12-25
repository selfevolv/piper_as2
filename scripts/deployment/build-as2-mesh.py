"""Bake Unitree visual meshes in their URDF link frames for Orin."""
import argparse
from pathlib import Path
import sys
from xml.etree import ElementTree as ET

import numpy as np
from scipy.ndimage import binary_fill_holes, distance_transform_edt
import trimesh

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from onboard.perception.body.nav_self_filter import origin


def build(directory, output):
    pitch = .002
    data = dict(pitch=pitch)
    robot = ET.parse(directory/'as2.urdf')
    for link in robot.findall('link'):
        visual = link.find('visual')
        if visual is None:
            continue
        name = link.get('name')
        asset = visual.find('geometry/mesh')
        mesh = trimesh.load_mesh(directory/Path(asset.get('filename')).name)
        mesh.apply_scale(np.fromstring(asset.get('scale', '1 1 1'), sep=' '))
        mesh.apply_transform(origin(visual))
        voxels = mesh.voxelized(pitch)
        # Same clearance as the URDF filter, including zero for the torso.
        margin = 0 if name == 'base_link' else 5
        solid = binary_fill_holes(np.pad(voxels.matrix, margin))
        if margin:
            solid = distance_transform_edt(~solid) <= margin
        data[name] = solid
        data[name+'_origin'] = voxels.translation - margin*pitch
    if len(data) != 35:
        raise ValueError('Expected 17 Unitree AS2 visual meshes')
    np.savez_compressed(output, **data)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    build(args.directory, args.output)
