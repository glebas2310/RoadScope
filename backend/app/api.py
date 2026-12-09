from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import time
from datetime import date

from .database import Database, decode_row, encode, now, uid
from .geo import area_geometry
from .jobs import JobManager, TERMINAL, upload_id
from .model_config import WEIGHTS, model_record
from .providers import OSM_IMPORT_LIMIT, ProviderError, mapillary_image, mapillary_list, parse_road_export, road_network, search_places
from .results import export_csv, export_geojson, summary
from .settings import TokenStore

TILES = os.environ.get("ROADSCOPE_RASTER_TILES", "https://tile.openstreetmap.org/{z}/{x}/{y}.png")


class API:
    def __init__(self, directory):
        directory.mkdir(parents=True, exist_ok=True)
        self.db = Database(directory / "roadscope.sqlite3")
        self.tokens = TokenStore(directory)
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
        token = self.tokens.read()
        if not token:
            raise ProviderError("Добавьте токен Mapillary в настройках.", 409)
        return token

    def model_status(self):
        if self.jobs.detector is not None:
            return self.jobs.detector.record(), True
        runtime = all(importlib.util.find_spec(x) for x in ("torch", "cv2", "PIL", "numpy", "ultralytics"))
        return model_record() if runtime and WEIGHTS.is_file() else None, runtime

    def dispatch(self, method, endpoint, query, body):
        match method, endpoint:
            case "GET", ["health"]:
                return {"status": "ok"}
            case "GET", ["system", "status" | "capabilities"]:
                model, runtime = self.model_status()
                return {"database": "ok", "mapillary_configured": self.tokens.file.exists(),
                        "mapillary_inference": False, "ml_runtime": runtime, "model": model,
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
                token = str(body.get("token", "")).strip()
                if not 10 <= len(token) <= 4096 or not token.isascii() or not all(32 < ord(c) < 127 for c in token):
                    raise ValueError("Введите действительный токен Mapillary.")
                # A small valid bbox checks authorization independently of whether imagery exists.
                mapillary_list(token, [[37.61, 55.75], [37.612, 55.75], [37.612, 55.752],
                                      [37.61, 55.752], [37.61, 55.75]], limit=1)
                self.tokens.save(token)
                return {"configured": True, "validated": True}
            case "DELETE", ["integrations", "mapillary", "token"]:
                self.tokens.delete()
                return {"configured": False}
            case "GET", ["mapillary", "images" | "coverage"]:
                ring = self.area(query.get("area_id"))["geometry"]["coordinates"][0]
                start = date.fromisoformat(query["from"]).isoformat() if query.get("from") else None
                end = date.fromisoformat(query["to"]).isoformat() if query.get("to") else None
                if start and end and start > end:
                    raise ValueError("Начальная дата позже конечной.")
                result = mapillary_list(self.token(), ring, start=start, end=end)
                with self.db.connect() as db:
                    db.executemany("INSERT OR REPLACE INTO mapillary_images VALUES (?,?,?)",
                                   ((image["id"], encode(image), now()) for image in result["images"]))
                return result
            case "GET", ["mapillary", "images", image_id]:
                return mapillary_image(self.token(), image_id)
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
                geometry = self.area(ident)["geometry"]
                key = hashlib.sha256(encode(geometry).encode()).hexdigest()
                roads = self.cached(f"roads:{key}", 86400, lambda: road_network(geometry["coordinates"][0]))
                self.db.save_roads(ident, roads)
                return roads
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
