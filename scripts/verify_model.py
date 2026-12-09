"""Verify the fixed detector and score a labelled YOLO test directory."""

import argparse
import csv
from io import StringIO
from pathlib import Path
import tempfile
import time

from backend.app.api import API
from backend.app.jobs import TERMINAL
from backend.app.model_config import CONFIG


def iou(first, second):
    a, b, c, d = first
    e, f, g, h = second
    common = max(0, min(c, g) - max(a, e)) * max(0, min(d, h) - max(b, f))
    return common / max((c - a) * (d - b) + (g - e) * (h - f) - common, 1e-9)


def ground_truth(path, width, height):
    boxes = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        kind, x, y, w, h = map(float, line.split())
        if kind == CONFIG["class_id"]:
            boxes.append(((x - w / 2) * width, (y - h / 2) * height,
                          (x + w / 2) * width, (y + h / 2) * height))
    return boxes


def start_analysis(api, paths):
    uploaded = [
        {"name": path.name, **api.dispatch("POST", ["uploads"], {}, path.read_bytes())}
        for path in paths
    ]
    ident = api.dispatch("POST", ["analyses"], {}, {"images": uploaded})["id"]
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        run = api.run(ident)
        if run["status"] in TERMINAL and api.jobs.running is None:
            if run["status"] != "COMPLETED" or run["failed_images"]:
                raise RuntimeError(f"RoadScope analysis failed: {run}")
            return api.dispatch("GET", ["analyses", ident, "summary"], {}, {})
        time.sleep(0.05)
    raise TimeoutError("RoadScope analysis timed out")


def verify_stored_results(api, report):
    images = {image["id"]: image for image in report["images"]}
    for detection in report["detections"]:
        image = images[detection["image_id"]]
        left, top, right, bottom = detection["bbox"]
        assert detection["class_name"] == CONFIG["class_name"]
        assert CONFIG["confidence"] <= detection["confidence"] <= 1
        assert 0 <= left < right <= image["width"] and 0 <= top < bottom <= image["height"]
        preview, mime, _ = api.dispatch("GET", ["previews", image["id"]], {}, {})
        assert preview.startswith(b"\xff\xd8") and mime == "image/jpeg"
    exported, _, _ = api.dispatch("GET", ["exports", report["run"]["id"], "csv"], {}, {})
    rows = list(csv.DictReader(StringIO(exported.decode("utf-8-sig"))))
    assert len(rows) == len(report["detections"])


def verify_dataset(dataset):
    paths = sorted(p for p in (dataset / "images").iterdir()
                   if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"))
    assert len(paths) >= 2, "At least two labelled images are required"
    with tempfile.TemporaryDirectory() as directory:
        api = API(Path(directory))
        reports = [start_analysis(api, paths[:1])]
        detector = api.jobs.detector
        for offset in range(1, len(paths), 80):
            reports.append(start_analysis(api, paths[offset:offset + 80]))
            assert api.jobs.detector is detector
        total = true = false = rejected = 0
        for report in reports:
            if report["detections"]:
                verify_stored_results(api, report)
            rejected += report["run"]["rejected_images"]
            by_image = {}
            for item in report["detections"]:
                by_image.setdefault(item["image_id"], []).append(item)
            for image in report["images"]:
                boxes = ground_truth(dataset / "labels" / (Path(image["name"]).stem + ".txt"),
                                     image["width"], image["height"])
                total += len(boxes)
                for detection in sorted(by_image.get(image["id"], []), key=lambda row: -row["confidence"]):
                    overlap, index = max(((iou(detection["bbox"], box), i) for i, box in enumerate(boxes)),
                                         default=(0, -1))
                    if overlap >= 0.5:
                        true += 1
                        del boxes[index]
                    else:
                        false += 1
        assert true > 0
        precision = true / (true + false)
        recall = true / total
        print(f"{len(paths)} images, {rejected} rejected before inference, {detector.device}")
        print(f"TP={true}, FP={false}, GT={total}")
        print(f"Precision={precision:.2%}, Recall={recall:.2%}, F1={2*precision*recall/(precision+recall):.2%}, "
              f"Score={(true-false)/total:.2%}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("dataset", type=Path)
    verify_dataset(parser.parse_args().dataset)
