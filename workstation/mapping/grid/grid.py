"""AS2 scan evidence and ROS trinary map output. Array row zero is south."""
import numpy as np
from PIL import Image

OCCUPIED, UNKNOWN, FREE = 0, 127, 254


def vote(layers, points, position, x, y):
    """One vote per scan and cell, optionally separated into 5 cm obstacle bands."""
    ground, obstacles, uncertain = layers
    z = points[:, 2]
    near = (np.linalg.norm(points[:, :2] - position, axis=1) < .70) & (z < .25)
    above = (z >= .10) & (z <= 1.20) & ~near
    ambiguous = ((z > .055) & ((z < .10) | near)) | (z < -.08)
    # Buffered advanced indexing increments repeated indices only once.
    for layer, mask in ((ground, abs(z) <= .055), (obstacles, above), (uncertain, ambiguous)):
        indices = (y[mask], x[mask])
        if layer.ndim == 3:
            band = np.floor((z[mask] - .10) / .05).astype(int)
            indices = (band, *indices)
        layer[indices] += 1


def classify(ground, obstacle, uncertain, *, allow_single_hit=False):
    clear = obstacle == 0
    if allow_single_hit:
        clear |= (obstacle == 1) & (ground >= 10)
    clear &= (ground >= 3) & (uncertain < np.maximum(3, ground))
    return np.select([obstacle >= 3, clear], [OCCUPIED, FREE], UNKNOWN).astype(np.uint8)


def counts(pixels):
    return {name: int(np.count_nonzero(pixels == value))
            for name, value in (("occupied", OCCUPIED), ("unknown", UNKNOWN), ("free", FREE))}


def save_grid(folder, pixels, resolution, origin):
    # YAML bytes participate in the reference map digest. Preserve coordinate formatting.
    x, y = origin
    Image.fromarray(pixels[::-1]).save(folder/"map.pgm")
    (folder/"map.yaml").write_text(
        f"image: map.pgm\nmode: trinary\nresolution: {resolution}\norigin: [{x}, {y}, 0.0]\n"
        "negate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.25\n", encoding="ascii")


def rotated_pixels(grid, rotation):
    from scipy.ndimage import affine_transform

    # Array row zero is south. Rotate cell corners for bounds and centers for sampling.
    w, h = grid["width"], grid["height"]
    src = np.asarray(grid["pixels"], np.uint8).reshape(h, w)
    corners = np.array([[0, 0], [w, 0], [0, h], [w, h]]) @ rotation.T
    low = corners.min(axis=0)
    width, height = np.ceil(corners.max(axis=0) - low).astype(int)
    if width * height > 16 * 1024**2:
        raise ValueError("旋转后地图超过当前栅格处理内存预算")
    inverse = rotation.T
    offset = inverse @ (low + .5) - .5
    # An explicit unknown border keeps half-cell sampling correct on the
    # older SciPy shipped with ROS Foxy, which lacks mode="grid-constant".
    padded = np.pad(src, 1, constant_values=UNKNOWN)
    pixels = affine_transform(padded, inverse[::-1, ::-1], offset[::-1] + 1, (height, width),
                              order=0, mode="constant", cval=UNKNOWN)
    # Inverse sampling alone can skip a thin obstacle. Retain its projected center too.
    rows, cols = np.nonzero(src == OCCUPIED)
    hits = np.floor((np.column_stack((cols, rows)) + .5) @ rotation.T - low).astype(int)
    pixels[hits[:, 1], hits[:, 0]] = OCCUPIED
    resolution = grid["resolution"]
    origin = rotation @ grid["origin"] + low * resolution
    return pixels, origin
