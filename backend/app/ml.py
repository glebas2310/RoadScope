from __future__ import annotations

import math
import os
from dataclasses import dataclass

from .model_config import CONFIG, WEIGHTS, checkpoint_digest, model_record


@dataclass
class PreparedImage:
    pixels: object
    width: int
    height: int
    camera: tuple[float, float] | None
    heading: float | None
    captured_at: str | None
    quality: float
    rejection: str | None


def dependencies():
    try:
        import cv2
        import numpy
        import torch
        from PIL import Image
    except (ImportError, OSError) as exc:
        raise ValueError("Среда ML недоступна. Проверьте установку RoadScope.") from exc
    return cv2, numpy, torch, Image


class Detector:
    def __init__(self):
        if not WEIGHTS.is_file():
            raise ValueError(f"Не найден файл {WEIGHTS.name}. Проверьте установку RoadScope.")
        if checkpoint_digest(WEIGHTS) != CONFIG["sha256"]:
            raise ValueError(f"Контрольная сумма {WEIGHTS.name} не совпадает с конфигурацией.")

        self.cv2, _, torch, _ = dependencies()
        torch.set_num_threads(min(4, os.cpu_count() or 1))
        self.cv2.setNumThreads(1)
        self.device = CONFIG["device"]
        if self.device == "auto":
            self.device = "cuda:0" if torch.cuda.is_available() else "cpu"
        try:
            from ultralytics import YOLO

            self.model = YOLO(str(WEIGHTS))
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            raise ValueError(f"Не удалось загрузить {WEIGHTS.name}: {exc}") from exc
        name = self.model.names.get(CONFIG["class_id"])
        if self.model.task != "detect" or not name or name.casefold() != CONFIG["class_name"].casefold():
            raise ValueError(f"В весах ожидается детектор класса {CONFIG['class_id']} — {CONFIG['class_name']}.")

    def record(self):
        return model_record(self.device)

    def predict(self, rgb):
        height, width = rgb.shape[:2]
        result = self.model.predict(
            self.cv2.cvtColor(rgb, self.cv2.COLOR_RGB2BGR),
            conf=CONFIG["confidence"],
            iou=CONFIG["nms_iou"],
            imgsz=CONFIG["image_size"],
            classes=[CONFIG["class_id"]],
            device=self.device,
            verbose=False,
        )[0]
        if result.orig_shape != (height, width):
            raise ValueError("Размер изображения в результатах детектора расходится с оригиналом.")
        if result.boxes is None:
            return []
        detections = []
        for values in result.boxes.data.cpu().tolist():
            left, top, right, bottom, score, label = values
            if label != CONFIG["class_id"] or not all(math.isfinite(v) for v in values) or not CONFIG["confidence"] <= score <= 1:
                raise ValueError("Детектор вернул недопустимый класс или confidence.")
            bbox = [max(0., left), max(0., top), min(width, right), min(height, bottom)]
            if bbox[0] < bbox[2] and bbox[1] < bbox[3]:
                detections.append({"class_name": CONFIG["class_name"], "confidence": score, "bbox": bbox})
        return detections



def prepare_image(path):
    cv2, np, _, Image = dependencies()
    from PIL import ImageOps

    with Image.open(path) as image:
        if image.width * image.height > 45_000_000:
            raise ValueError("Снимок превышает 45 мегапикселей.")
        exif = image.getexif()
        gps = exif.get_ifd(34853)
        captured = exif.get(36867)
        pixels = np.asarray(ImageOps.exif_transpose(image).convert("RGB"))
    height, width = pixels.shape[:2]
    camera = None
    try:
        lat, lon = (sum(float(v) / scale for v, scale in zip(gps[key], (1, 60, 360))) for key in (2, 4))
        camera = (lon * (-1 if gps[3] == "W" else 1), lat * (-1 if gps[1] == "S" else 1))
        if not (-180 <= camera[0] <= 180 and -85 <= camera[1] <= 85):
            camera = None
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        pass
    heading = None
    try:
        if gps.get(16) == "T":
            value = float(gps[17])
            heading = value % 360 if math.isfinite(value) else None
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        pass
    gray = cv2.cvtColor(cv2.resize(pixels, (512, 288)), cv2.COLOR_RGB2GRAY)
    brightness = float(gray.mean())
    blur = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    quality = round(min(1.0, blur / 100) * (1 - abs(brightness - 127.5) / 127.5), 3)
    rejection = None
    if min(width, height) < 240:
        rejection = "Низкое разрешение"
    elif brightness < 28 or brightness > 235:
        rejection = "Недостаточная или чрезмерная экспозиция"
    elif blur < 18:
        rejection = "Сильное размытие"
    return PreparedImage(pixels, width, height, camera, heading, captured, quality, rejection)
