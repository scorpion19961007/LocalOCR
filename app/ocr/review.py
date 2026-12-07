"""Optional bounded enhancement for scan inputs; the original QImage is never changed."""
import math
import statistics


def improve(image):
    import cv2
    import numpy as np

    height, width = image.shape[:2]
    ratio = min(1.0, 1300 / max(height, width))
    probe = cv2.resize(image, (max(1, round(width * ratio)), max(1, round(height * ratio))),
                       interpolation=cv2.INTER_AREA) if ratio < 1 else image
    gray = cv2.cvtColor(probe, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 45, 135)
    run = max(32, gray.shape[1] // 9)
    lines = cv2.HoughLinesP(edges, 1, math.pi / 180, max(20, run // 2),
                            minLineLength=run, maxLineGap=12)
    angle = 0.0
    if lines is not None:
        values = [math.degrees(math.atan2(int(y2) - int(y1), int(x2) - int(x1)))
                  for x1, y1, x2, y2 in lines[:, 0, :] if x2 > x1]
        values = [v for v in values if abs(v) <= 8]
        if len(values) >= 3:
            estimate = statistics.median(values)
            spread = statistics.median(abs(v - estimate) for v in values)
            if 0.7 <= abs(estimate) <= 8 and spread < 1.1:
                angle = estimate
    if angle:
        theta = math.radians(angle)
        cos, sin = abs(math.cos(theta)), abs(math.sin(theta))
        new_width = math.ceil(width * cos + height * sin)
        new_height = math.ceil(height * cos + width * sin)
        if new_width * new_height <= 32_000_000:
            matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1)
            matrix[0, 2] += (new_width - width) / 2
            matrix[1, 2] += (new_height - height) / 2
            image = cv2.warpAffine(image, matrix, (new_width, new_height), borderValue=(255, 255, 255))
    lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)
    light = np.ascontiguousarray(lab[:, :, 0])
    light = cv2.bilateralFilter(light, 3, 10, 2)
    lab[:, :, 0] = cv2.createCLAHE(clipLimit=1.6, tileGridSize=(8, 8)).apply(light)
    return cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)
