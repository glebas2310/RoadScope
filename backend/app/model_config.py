import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG = json.loads(Path(__file__).with_name("detector.json").read_text(encoding="utf-8"))

WEIGHTS = ROOT / CONFIG["weights"]


def checkpoint_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def model_record(device=None):
    return {
        "id": CONFIG["sha256"],
        "name": CONFIG["weights"],
        "weights_path": str(WEIGHTS),
        "sha256": CONFIG["sha256"],
        "format": "ultralytics",
        "classes": [CONFIG["class_name"]],
        "metadata": {
            "size": CONFIG["image_size"],
            "confidence": CONFIG["confidence"],
            "nms": CONFIG["nms_iou"],
            "class_id": CONFIG["class_id"],
            "preprocess": "letterbox",
            "device": device or CONFIG["device"],
        },
    }
