from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import datetime

from .geo import distance

SOURCE = "Локальные снимки пользователя"
METHOD = "manual-confirmations-per-image-v1"
AREA_METHOD = "estimated-potholes-per-observed-km-v1"


def box_overlap(a, b):
    intersection = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - intersection
    return intersection / union if union > 0 else 0


def deduplicate(detections, images):
    accepted = defaultdict(list)
    ordered = sorted(detections, key=lambda d: (d["review_status"] == "confirmed", d["confidence"]), reverse=True)
    for detection in ordered:
        if detection["review_status"] == "false_positive":
            continue
        image = images[detection["image_id"]]
        sequence = (image["source_metadata"] or {}).get("sequence")
        if isinstance(sequence, dict):
            sequence = sequence.get("id")
        if not isinstance(sequence, str) or not image["camera"] or not image["captured_at"]:
            continue
        key = (detection["road_segment_id"], sequence, detection["class_name"])
        stamp = datetime.fromisoformat(image["captured_at"]).timestamp()
        box = [value / (image["width"] if index % 2 == 0 else image["height"])
               for index, value in enumerate(detection["bbox"])]
        for other, camera, time, previous, matched in accepted[key]:
            if (image["id"] != other["image_id"] and image["id"] not in matched and abs(stamp - time) <= 8
                    and distance(image["camera"], camera) <= 12 and box_overlap(box, previous) >= 0.65):
                detection["duplicate_of"] = other["id"]
                matched.add(image["id"])
                break
        else:
            accepted[key].append((detection, image["camera"], stamp, box, set()))


def observed_meters(positions, length):
    end = total = 0.0
    for position in sorted(positions):
        left, right = max(0, position - 25), min(length, position + 25)
        total += max(0, right - max(left, end))
        end = max(end, right)
    return total


def summary(db, run):
    roads = db.roads(run["id"], analysis=True)
    images, detections = db.results(run["id"])
    area_analysis = run.get("source") == "mapillary"
    if area_analysis:
        deduplicate(detections, {item["id"]: item for item in images})
    usable = defaultdict(int)
    positions = defaultdict(list)
    observations = defaultdict(int)
    confirmed_weight = defaultdict(float)
    quality = {item["id"]: item["image_quality"] or 0 for item in images}
    for item in images:
        if item["status"] == "COMPLETED" and item["road_segment_id"]:
            usable[item["road_segment_id"]] += 1
            if item["position_m"] is not None:
                positions[item["road_segment_id"]].append(item["position_m"])
    kept = [d for d in detections if d["review_status"] != "false_positive" and not d.get("duplicate_of")]
    for detection in kept:
        road = detection["road_segment_id"]
        if road:
            observations[road] += 1
            if detection["review_status"] == "confirmed":
                confirmed_weight[road] += detection["confidence"] * quality[detection["image_id"]]
    segments = []
    for road in roads:
        ident = road["id"]
        if area_analysis:
            observed = observed_meters(positions[ident], road["length_m"])
            index = observations[ident] * 1000 / observed if observed else None
        else:
            observed = road["length_m"] if usable[ident] else 0
            index = confirmed_weight[ident] / usable[ident] if confirmed_weight[ident] else None
        segments.append({**road, "observation_count": observations[ident], "valid_image_count": usable[ident],
                         "damage_index": round(index, 4) if index is not None else None,
                         "observed_length_m": observed, "quality_score": None,
                         "status": "Обследована часть дороги" if usable[ident] else "Недостаточно данных"})
    length = sum(r["length_m"] for r in roads)
    observed = sum(r["observed_length_m"] for r in segments)
    dates = sorted({i["captured_at"][:10] for i in images if i["status"] == "COMPLETED" and i["captured_at"]})
    return {"run": run, "source": "Mapillary" if area_analysis else SOURCE,
            "scoring_version": AREA_METHOD if area_analysis else METHOD, "calibrated": False,
            "images": images, "detections": detections, "segments": segments, "pothole_count": len(kept),
            "length_m": length if roads else None, "observed_length_m": observed if roads else None,
            "coverage": observed / length if length else None, "capture_dates": dates,
            "damage_index": round(len(kept) * 1000 / observed, 2) if area_analysis and observed else None,
            "valid_images": sum(i["status"] == "COMPLETED" for i in images)}

def export_geojson(report):
    run = report["run"]
    meta = {"analysis_id": run["id"], "started_at": run["started_at"], "status": run["status"],
            "source": report["source"], "model": run["model_snapshot"]["name"], "model_sha256": run["model_id"],
            "scoring_version": report["scoring_version"], "calibrated": False,
            "processed_images": run["processed_images"], "observations": report["pothole_count"],
            "attribution": "© OpenStreetMap contributors; " + report["source"]}
    features = []
    for segment in report["segments"]:
        properties = {key: value for key, value in segment.items() if key != "coordinates"}
        features.append({"type": "Feature", "id": segment["id"], "geometry": {
            "type": "LineString", "coordinates": segment["coordinates"]},
            "properties": {**meta, **properties, "kind": "road_segment"}})
    for image in report["images"]:
        if image["camera"]:
            features.append({"type": "Feature", "id": image["id"], "geometry": {
                "type": "Point", "coordinates": image["camera"]},
                "properties": {**meta, "kind": "camera_position", "image": image["name"],
                               "road_segment_id": image["road_segment_id"],
                               "location_confidence": image["location_confidence"]}})
    return {"type": "FeatureCollection", "properties": meta, "features": features}


def export_csv(report):
    run = report["run"]
    output = io.StringIO(newline="")
    fields = ["analysis_id", "started_at", "status", "source", "model_sha256", "scoring_version", "calibrated",
              "processed_images", "total_observations", "image", "class", "confidence", "box_px",
              "camera_lon", "camera_lat", "road_segment", "location_confidence", "review_status", "attribution"]
    writer = csv.DictWriter(output, fields)
    writer.writeheader()
    meta = {"analysis_id": run["id"], "started_at": run["started_at"], "status": run["status"],
            "source": report["source"], "model_sha256": run["model_id"], "scoring_version": report["scoring_version"],
            "calibrated": "false", "processed_images": run["processed_images"],
            "total_observations": report["pothole_count"],
            "attribution": "© OpenStreetMap contributors; " + report["source"]}
    for detection in report["detections"]:
        name = detection["image_name"]
        label = detection["class_name"]
        name = "'" + name if name.lstrip().startswith(("=", "+", "-", "@")) else name
        label = "'" + label if label.lstrip().startswith(("=", "+", "-", "@")) else label
        lon, lat = detection["camera"] or ("", "")
        writer.writerow({**meta, "image": name, "class": label, "confidence": detection["confidence"],
                         "box_px": " ".join(f"{x:.3f}" for x in detection["bbox"]), "camera_lon": lon,
                         "camera_lat": lat, "road_segment": detection["road_segment_id"],
                         "location_confidence": detection["location_confidence"],
                         "review_status": detection["review_status"]})
    if not report["detections"]:
        writer.writerow(meta)
    return output.getvalue().encode("utf-8-sig")
