from __future__ import annotations

import csv
import io
from collections import defaultdict

SOURCE = "Локальные снимки пользователя"
METHOD = "manual-confirmations-per-image-v1"


def summary(db, run):
    roads = db.roads(run["id"], analysis=True)
    images, detections = db.results(run["id"])
    usable = defaultdict(int)
    observations = defaultdict(int)
    confirmed_weight = defaultdict(float)
    quality = {item["id"]: item["image_quality"] or 0 for item in images}
    for item in images:
        if item["status"] == "COMPLETED" and item["road_segment_id"]:
            usable[item["road_segment_id"]] += 1
    for detection in detections:
        road = detection["road_segment_id"]
        if road and detection["review_status"] != "false_positive":
            observations[road] += 1
            if detection["review_status"] == "confirmed":
                confirmed_weight[road] += detection["confidence"] * quality[detection["image_id"]]
    segments = []
    for road in roads:
        ident = road["id"]
        segments.append({**road, "observation_count": observations[ident], "valid_image_count": usable[ident],
                         "damage_index": round(confirmed_weight[ident] / usable[ident], 4) if confirmed_weight[ident] else None,
                         "quality_score": None,
                         "status": "Наблюдения есть" if usable[ident] else "Недостаточно данных"})
    length = sum(r["length_m"] for r in roads)
    observed = sum(r["length_m"] for r in segments if r["valid_image_count"])
    has_network = bool(roads)
    return {"run": run, "source": SOURCE, "scoring_version": METHOD, "calibrated": False,
            "images": images, "detections": detections, "segments": segments,
            "length_m": length if has_network else None, "observed_length_m": observed if has_network else None,
            "coverage": observed / length if length else None,
            "valid_images": sum(i["status"] == "COMPLETED" for i in images)}


def export_geojson(report):
    run = report["run"]
    meta = {"analysis_id": run["id"], "started_at": run["started_at"], "status": run["status"],
            "source": report["source"], "model": run["model_snapshot"]["name"], "model_sha256": run["model_id"],
            "scoring_version": report["scoring_version"], "calibrated": False,
            "processed_images": run["processed_images"], "observations": len(report["detections"]),
            "attribution": "© OpenStreetMap contributors; пользовательские снимки"}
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
            "source": report["source"], "model_sha256": run["model_id"], "scoring_version": METHOD,
            "calibrated": "false", "processed_images": run["processed_images"],
            "total_observations": len(report["detections"]),
            "attribution": "© OpenStreetMap contributors; пользовательские снимки"}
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
