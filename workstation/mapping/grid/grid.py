"""ROS trinary map output. Array row zero is south."""
import numpy as np
from PIL import Image

OCCUPIED, UNKNOWN, FREE = 0, 127, 254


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
