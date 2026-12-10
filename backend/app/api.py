from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import threading
import time
from datetime import date

from .area_analysis import discover_images
from .database import Database, decode_row, encode, now, uid
from .geo import area_geometry
from .jobs import JobManager, TERMINAL, upload_id
from .model_config import WEIGHTS, model_record
from .providers import (
    OSM_IMPORT_LIMIT, MapillaryError, ProviderError, mapillary_image,
    mapillary_probe, parse_road_export, road_network, search_places,
)
from .results import export_csv, export_geojson, summary
from .settings import TokenStore

TILES = os.environ.get("ROADSCOPE_RASTER_TILES", "https://tile.openstreetmap.org/{z}/{x}/{y}.png")


class API:
    def __init__(self, directory):
        directory.mkdir(parents=True, exist_ok=True)
        self.db = Database(directory / "roadscope.sqlite3")
        self.tokens = TokenStore(directory)
        self.mapillary_lock = threading.Lock()
        try:
            configured = bool(self.tokens.read())
        except (OSError, RuntimeError, UnicodeError):
            self.mapillary_status = {"configured": False, "state": "storage", "detail": "Не удалось прочитать токен из хранилища Windows."}
        else:
            self.mapillary_status = {"configured": configured, "state": "saved" if configured else "missing"}
        self.jobs = JobManager(self.db, directory)

    def cached(self, key, ttl, load):
        with self.db.connect() as db:
            row = db.execute("SELECT * FROM source_cache WHERE key=?", (key,)).fetchone()
            if row and time.time() - row["updated_at"] <= ttl:
                return decode_row(row, "payload")["payload"]
        result = load()
        with self.db.connect() as db:
            db.execute("INSERT OR REPLACE INTO source_cache VALUES (?,?,?)", (key, encode(result), time.time()))
        return result

    def area(self, ident):
        result = self.db.area(ident)
        if not result:
            raise ProviderError("Территория не найдена.", 404)
        return result

    def run(self, ident):
        result = self.db.run(ident)
        if not result:
            raise ProviderError("Обследование не найдено.", 404)
        return result

    def token(self):
        try:
            token = self.tokens.read()
        except (OSError, RuntimeError, UnicodeError):
            raise MapillaryError("storage", "Не удалось прочитать токен из хранилища Windows.") from None
        if not token:
            raise MapillaryError("missing", "Добавьте токен Mapillary в настройках.", 409)
        return token

    def mapillary_request(self, operation, *, candidate=None, checking=False):
        with self.mapillary_lock:
            configured = self.mapillary_status["configured"]
            if checking:
                self.mapillary_status = {"configured": configured, "state": "checking"}
            try:
                result = operation(self.token() if candidate is None else candidate)
                if candidate is not None:
                    try:
                        self.tokens.save(candidate)
                    except (OSError, RuntimeError):
                        raise MapillaryError("storage", "Не удалось сохранить токен в хранилище Windows.") from None
            except MapillaryError as exc:
                self.mapillary_status = {
                    "configured": configured and exc.state != "missing", "state": exc.state, "detail": str(exc)
                }
                raise
            self.mapillary_status = {"configured": True, "state": "connected"}
            return result

    def model_status(self):
        if self.jobs.detector is not None:
            return self.jobs.detector.record(), True
        runtime = all(importlib.util.find_spec(x) for x in ("torch", "cv2", "PIL", "numpy", "ultralytics"))
        return model_record() if runtime and WEIGHTS.is_file() else None, runtime

    def load_roads(self, area):
        geometry = area["geometry"]
        key = hashlib.sha256(encode(geometry).encode()).hexdigest()
        roads = self.cached(f"roads:{key}", 86400, lambda: road_network(geometry["coordinates"][0]))
        self.db.save_roads(area["id"], roads)
        return roads

    def survey_roads(self, area):
        return self.db.roads(area["id"]) or self.load_roads(area)

    def dispatch(self, method, endpoint, query, body):
        match method, endpoint:
            case "GET", ["health"]:
                return {"status": "ok"}
            case "GET", ["system", "status" | "capabilities"]:
                model, runtime = self.model_status()
                mapillary = self.mapillary_status
                return {"database": "ok", "mapillary_configured": mapillary["configured"], "mapillary": mapillary,
                        "mapillary_inference": bool(model), "ml_runtime": runtime, "model": model,
                        "model_config": model or model_record(),
                        "road_import_limit": OSM_IMPORT_LIMIT,
                        "model_missing": not WEIGHTS.is_file(),
                        "tiles": TILES,
                        "tile_attribution": os.environ.get("ROADSCOPE_TILE_ATTRIBUTION", "© OpenStreetMap contributors")}
            case "GET", ["places"]:
                term = query.get("q", "").strip()
                if not 2 <= len(term) <= 150:
                    raise ValueError("Введите от 2 до 150 символов.")
                return self.cached("geocode:" + term.casefold(), 7 * 86400, lambda: search_places(term))
            case "POST", ["integrations", "mapillary", "validate"]:
                value = body.get("token")
                token = value.strip() if isinstance(value, str) else ""
                if not 10 <= len(token) <= 4096 or not all(32 < ord(c) < 127 for c in token):
                    exc = MapillaryError("invalid", "Введите токен Mapillary без префикса OAuth и внутренних пробелов.", 422)
                    with self.mapillary_lock:
                        self.mapillary_status = {**self.mapillary_status, "state": exc.state, "detail": str(exc)}
                    raise exc
                count = self.mapillary_request(mapillary_probe, candidate=token, checking=True)
                return {"configured": True, "validated": True, "image_count": count}
            case "POST", ["integrations", "mapillary", "recheck"]:
                count = self.mapillary_request(mapillary_probe, checking=True)
                return {"configured": True, "validated": True, "image_count": count}
            case "DELETE", ["integrations", "mapillary", "token"]:
                with self.mapillary_lock:
                    self.tokens.delete()
                    self.mapillary_status = {"configured": False, "state": "missing"}
                return {"configured": False}
            case "GET", ["mapillary", "images" | "coverage"]:
                ring = self.area(query.get("area_id"))["geometry"]["coordinates"][0]
                start = date.fromisoformat(query["from"]).isoformat() if query.get("from") else None
                end = date.fromisoformat(query["to"]).isoformat() if query.get("to") else None
                if start and end and start > end:
                    raise ValueError("Начальная дата позже конечной.")
                result = self.mapillary_request(lambda token: discover_images(token, ring, start=start, end=end))
                with self.db.connect() as db:
                    db.executemany("INSERT OR REPLACE INTO mapillary_images VALUES (?,?,?)",
                                   ((image["id"], encode(image), now()) for image in result["images"]))
                return result
            case "GET", ["mapillary", "images", image_id]:
                return self.mapillary_request(lambda token: mapillary_image(token, image_id))
            case "POST", ["areas"]:
                geom = area_geometry(body)
                name = str(body.get("name") or "Территория").strip()[:150] or "Территория"
                item = {"id": uid(), "name": name, "geometry": geom, "created_at": now()}
                with self.db.connect() as db:
                    db.execute("INSERT INTO areas VALUES (?,?,?,?)",
                               (item["id"], item["name"], encode(geom), item["created_at"]))
                return item
            case "GET", ["areas"]:
                with self.db.connect() as db:
                    return [decode_row(row, "geometry") for row in db.execute("SELECT * FROM areas ORDER BY rowid DESC")]
            case "GET", ["areas", ident]:
                return self.area(ident)
            case "DELETE", ["areas", ident]:
                self.area(ident)
                with self.db.connect() as db:
                    db.execute("DELETE FROM areas WHERE id=?", (ident,))
                return {"deleted": True}
            case "POST", ["areas", ident, "roads"]:
                return self.load_roads(self.area(ident))
            case "POST", ["areas", ident, "roads", "import"]:
                geometry = self.area(ident)["geometry"]
                try:
                    raw = json.loads(body)
                except (ValueError, RecursionError):
                    raise ValueError("Не удалось прочитать JSON Overpass.") from None
                roads = parse_road_export(raw, geometry["coordinates"][0])
                if not roads:
                    raise ValueError("В файле не найдено автомобильных дорог внутри выбранной территории.")
                self.db.save_roads(ident, roads)
                return roads
            case "GET", ["segments"]:
                ident = self.area(query.get("area_id"))["id"]
                return self.db.roads(ident)
            case "GET", ["segments", ident]:
                with self.db.connect() as db:
                    item = db.execute("SELECT * FROM road_segments WHERE id=?", (ident,)).fetchone()
                    if not item:
                        raise ProviderError("Дорожный сегмент не найден.", 404)
                    return decode_row(item, "coordinates")
            case "GET", ["segments", ident, "detections" | "history"]:
                with self.db.connect() as db:
                    runs = db.execute("SELECT analysis_id FROM analysis_segments WHERE segment_id=?", (ident,)).fetchall()
                if endpoint[-1] == "history":
                    return [self.db.run(row[0]) for row in runs]
                return [d for row in runs for d in self.db.results(row[0])[1] if d["road_segment_id"] == ident]
            case "GET", ["models"]:
                model, _ = self.model_status()
                return [model] if model else []
            case "GET", ["models", "status"]:
                return self.model_status()[0]

            case "POST", ["uploads"]:
                return {"id": self.jobs.stage(body)}
            case "GET", ["previews", ident]:
                file = self.jobs.previews / f"{upload_id(ident)}.jpg"
                if not file.is_file():
                    raise ProviderError("Предпросмотр снимка недоступен.", 404)
                return file.read_bytes(), "image/jpeg", None
            case "POST", ["analyses"]:
                ident = self.jobs.start(body)
                return self.run(ident)
            case "POST", ["analyses", "territory"]:
                area = self.area(body.get("area_id"))
                model, _ = self.model_status()
                if not model:
                    raise ProviderError("Для обследования требуется модель samdutse.pt.", 409)
                ident = self.jobs.start({"area_id": area["id"]}, remote=(self.token(), self.survey_roads))
                return self.run(ident)
            case "GET", ["analyses"]:
                with self.db.connect() as db:
                    return [decode_row(row, "area_geojson", "model_snapshot") for row in
                            db.execute("SELECT * FROM analysis_runs ORDER BY rowid DESC LIMIT 150")]
            case "GET", ["analyses", ident]:
                return self.run(ident)
            case "GET", ["analyses", ident, "summary"]:
                return summary(self.db, self.run(ident))
            case "POST", ["analyses", ident, "cancel"]:
                self.run(ident)
                return {"requested": self.jobs.cancel(ident)}
            case "POST", ["detections", ident, "review"]:
                status = body.get("status")
                if status not in ("confirmed", "false_positive", "unreviewed"):
                    raise ValueError("Неизвестный статус проверки детекции.")
                with self.db.connect() as db:
                    if not db.execute("SELECT 1 FROM detections WHERE id=?", (ident,)).fetchone():
                        raise ProviderError("Детекция не найдена.", 404)
                    if status == "unreviewed":
                        db.execute("DELETE FROM review_feedback WHERE detection_id=?", (ident,))
                    else:
                        db.execute("INSERT OR REPLACE INTO review_feedback VALUES (?,?,?)", (ident, status, now()))
                return {"status": status}
            case "GET", ["exports", ident, "csv" | "geojson"]:
                run = self.run(ident)
                if run["status"] not in TERMINAL:
                    raise ProviderError("Дождитесь завершения обследования.", 409)
                report = summary(self.db, run)
                if endpoint[-1] == "csv":
                    return export_csv(report), "text/csv; charset=utf-8", f"roadscope-{ident[:8]}.csv"
                return encode(export_geojson(report)).encode(), "application/geo+json", f"roadscope-{ident[:8]}.geojson"
            case _:
                raise ProviderError("Запрошенное действие недоступно.", 404)
