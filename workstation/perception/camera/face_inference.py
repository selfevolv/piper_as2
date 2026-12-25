"""Analyze frames from the tab's existing AS2 WebRTC video track."""
from functools import cache
from pathlib import Path

import cv2
import numpy as np


@cache
def models():
    import onnxruntime as ort

    directory = Path.home() / ".insightface/models/buffalo_l"
    options = ort.SessionOptions()
    options.intra_op_num_threads = 4

    def network(filename):
        path = directory / filename
        if not path.is_file():
            raise ValueError(f"本机缺少人脸模型 {path}")
        session = ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
        name = session.get_inputs()[0].name
        return lambda blob: session.run(None, {name: blob})

    return network("det_10g.onnx"), network("w600k_r50.onnx")


def detect(image, detector):
    # InsightFace SCRFD defaults and two anchors per grid location.
    height, width = image.shape[:2]
    scale = 640 / max(width, height)
    resized = cv2.resize(image, (round(width * scale), round(height * scale)))
    padded = np.zeros((640, 640, 3), np.uint8)
    padded[:resized.shape[0], :resized.shape[1]] = resized
    blob = cv2.dnn.blobFromImage(padded, 1 / 128, (640, 640), (127.5,) * 3, True)
    # Match the SCRFD outputs by feature stride and channel count.
    outputs = {array.shape: array for array in detector(blob)}
    boxes, scores, landmarks = [], [], []
    for stride in (8, 16, 32):
        grid = 640 // stride
        count = grid * grid * 2
        confidence = outputs[count, 1][:, 0]
        for i in np.flatnonzero(confidence >= 0.5):
            row, col = divmod(i // 2, grid)
            center = np.float32([col, row]) * stride / scale
            distances = outputs[count, 4][i] * stride / scale
            x, y = np.maximum(center - distances[:2], 0)
            right, bottom = np.minimum(center + distances[2:], (width, height))
            if right <= x or bottom <= y:
                continue
            boxes.append([float(x), float(y), float(right - x), float(bottom - y)])
            scores.append(float(confidence[i]))
            landmarks.append(center + outputs[count, 10][i].reshape(5, 2) * stride / scale)
    if not boxes:
        return []
    indices = cv2.dnn.NMSBoxes(np.rint(boxes).astype(int).tolist(), scores, 0., 0.4)
    return [(dict(box=boxes[i], score=scores[i], embedding=None), landmarks[i])
            for i in np.asarray(indices).reshape(-1)]


def direction(points):
    """Approximate turn from the nose relative to both sides of the face."""
    # Project onto the eye line to remove roll. On unmirrored AS2 video,
    # the person's left is image right. Use the closest facial reference.
    eye_axis = points[1] - points[0]
    side_a, side_b = (points[:2] + points[3:]) / 2
    if (side_b - side_a) @ eye_axis <= 0:
        return None
    anchors = [(side_a + side_b) / 2, side_b, side_a]
    return ("front", "left", "right")[np.argmin(np.abs((anchors - points[2]) @ eye_axis))]


def observe(jpeg, extract):
    image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("无法解码前置相机画面")
    detector, recognizer = models()
    found = detect(image, detector)
    if extract and len(found) == 1:
        face, points = found[0]
        face["direction"] = direction(points)
        target = np.float32([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
                             [41.5493, 92.3655], [70.7299, 92.2041]])
        matrix, _ = cv2.estimateAffinePartial2D(points, target, method=cv2.LMEDS)
        if matrix is not None:
            crop = cv2.warpAffine(image, matrix, (112, 112))
            blob = cv2.dnn.blobFromImage(crop, 1 / 127.5, (112, 112), (127.5,) * 3, True)
            vector = recognizer(blob)[0].reshape(512)
            norm = np.linalg.norm(vector)
            if norm > 0 and np.isfinite(norm):
                face["embedding"] = (vector / norm).tolist()
    height, width = image.shape[:2]
    return dict(width=width, height=height, faces=[face for face, _ in found])
