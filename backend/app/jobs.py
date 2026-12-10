from __future__ import annotations

import logging
from io import BytesIO
import threading
import time
from pathlib import Path
from uuid import UUID

from .database import encode, now, uid
from .area_analysis import MAX_CONSECUTIVE_FAILURES, discover_images, download_frame, select_frames, temporary_failure
from .geo import contains, match_road
from .ml import Detector, prepare_image
from .model_config import model_record
from .providers import ProviderError

IMAGE_LIMIT = 18_000_000
MAX_IMAGES = 80
TERMINAL = {"COMPLETED", "FAILED", "CANCELLED"}


def upload_id(value):
    if not isinstance(value, str) or len(value) != 32 or UUID(value).hex != value:
        raise ValueError("Некорректный идентификатор файла.")
    return value


class JobManager:
    def __init__(self, database, directory: Path):
        self.db = database
        self.directory = directory
        self.uploads = directory / "uploads"
        self.previews = directory / "previews"
        self.uploads.mkdir(exist_ok=True)
        self.previews.mkdir(exist_ok=True)
        self.guard = threading.Lock()
        self.jobs = {}
        self.running = None
        self.detector = None

    def stage(self, data):
        if not data or len(data) > IMAGE_LIMIT:
            raise ValueError("Размер снимка должен быть от 1 байта до 18 МБ.")
        ident = uid()
        with self.guard:
            for old in self.uploads.iterdir():
                if old.is_file() and time.time() - old.stat().st_mtime > 7200:
                    old.unlink(missing_ok=True)
            if sum(1 for p in self.uploads.iterdir() if p.is_file()) >= MAX_IMAGES * 2:
                raise ValueError("Лимит временных файлов. Завершите или повторите отправку позднее.")
            (self.uploads / ident).write_bytes(data)
        return ident

    def start(self, body, *, remote=None):
        entries = body.get("images")
        if remote is None and (not isinstance(entries, list) or not 1 <= len(entries) <= MAX_IMAGES):
            raise ValueError(f"Выберите от 1 до {MAX_IMAGES} снимков.")
        items = []
        for item in entries or []:
            ident = upload_id(item.get("id"))
            name = str(item.get("name") or "Снимок").replace("\\", "/").rsplit("/", 1)[-1][:180]
            items.append((ident, name))
        if len({i[0] for i in items}) != len(items):
            raise ValueError("Удалите повторяющиеся файлы из анализа.")
        with self.guard:
            if self.running:
                raise ValueError("Дождитесь окончания текущего обследования или отмените его.")
            if any(not (self.uploads / ident).is_file() for ident, _ in items):
                raise ValueError("Один из файлов устарел. Выберите снимки заново.")
            area_id = body.get("area_id")
            area = self.db.area(area_id) if area_id else None
            if area_id and not area:
                raise ValueError("Сохранённая территория не найдена.")
            if remote is None and self.detector is None:
                self.detector = Detector()
            model = self.detector.record() if self.detector else model_record()
            roads = self.db.roads(area_id) if area and remote is None else []
            ident = uid()
            with self.db.connect() as db:
                db.execute("UPDATE model_registry SET active=0 WHERE active=1 AND id<>?", (model["id"],))
                db.execute(
                    """INSERT INTO model_registry VALUES (?,?,?,?,?,?,?,?,1)
                       ON CONFLICT(id) DO UPDATE SET name=excluded.name, weights_path=excluded.weights_path,
                       metadata=excluded.metadata, classes=excluded.classes, active=1""",
                    (model["id"], model["name"], model["weights_path"], model["sha256"], model["format"],
                     encode(model["classes"]), encode(model["metadata"]), now()),
                )
                db.execute(
                    """INSERT INTO analysis_runs
                       (id, area_id, area_name, area_geojson, model_id, model_snapshot, status, started_at, total_images, source)
                       VALUES (?, ?, ?, ?, ?, ?, 'PENDING', ?, ?, ?)""",
                    (ident, area_id, area["name"] if area else None, encode(area["geometry"]) if area else None,
                     model["id"], encode({k: v for k, v in model.items() if k != "weights_path"}), now(), len(items),
                     "mapillary" if remote else "local"),
                )
                db.executemany("INSERT INTO analysis_segments VALUES (?,?)", ((ident, road["id"]) for road in roads))
            cancel = threading.Event()
            self.jobs[ident] = cancel
            self.running = ident
            worker = threading.Thread(target=self.process, args=(ident, items, area, cancel, remote), daemon=True)
            worker.start()
        return ident

    def cancel(self, ident):
        with self.guard:
            event = self.jobs.get(ident)
            if event is None:
                return False
            event.set()
            return True

    def update(self, ident, status, error=None, detail=None):
        with self.db.connect() as db:
            db.execute("UPDATE analysis_runs SET status=?, finished_at=?, error_message=?, stage_detail=? WHERE id=?",
                       (status, now() if status in TERMINAL else None, error, detail, ident))

    def area_items(self, ident, area, cancel, remote):
        token, load_roads = remote
        self.update(ident, "LOADING_ROADS")
        roads = load_roads(area)
        if cancel.is_set():
            return []
        if not roads:
            raise ValueError("В границах территории не найдено автомобильных дорог.")
        with self.db.connect() as db:
            db.executemany("INSERT INTO analysis_segments VALUES (?,?)", ((ident, road["id"]) for road in roads))
        self.update(ident, "DISCOVERING")
        ring = area["geometry"]["coordinates"][0]
        found = discover_images(token, ring, cancel, lambda index, count: self.update(
            ident, "DISCOVERING", detail=f"Проверено тайлов Mapillary: {index} из {count}"))
        if cancel.is_set():
            return []
        self.update(ident, "SELECTING", detail=f"Найдено снимков: {len(found['images'])}")
        chosen, limited = select_frames(found["images"], lambda camera: self.db.nearby_roads(ident, camera), cancel)
        if not chosen and not cancel.is_set():
            raise ValueError("Mapillary не вернул подходящие снимки с надёжной привязкой к дорогам.")
        with self.db.connect() as db:
            db.execute("UPDATE analysis_runs SET total_images=?, coverage_limited=? WHERE id=?",
                       (len(chosen), int(found["limited"] or limited), ident))
        return [(candidate, f"Mapillary {candidate['id']}") for candidate in chosen]

    def process(self, ident, items, area, cancel, remote=None):
        final = "FAILED"
        error = "Анализ прервался. Проверьте модель и исходные файлы."
        try:
            if cancel.is_set():
                final, error = "CANCELLED", None
                return
            if remote:
                items = self.area_items(ident, area, cancel, remote)
            if cancel.is_set():
                final, error = "CANCELLED", None
                return
            if self.detector is None:
                self.update(ident, "LOADING_MODEL")
                self.detector = Detector()
            detector = self.detector
            consecutive_failures = 0
            last_network_error = None
            for upload, name in items:
                if cancel.is_set():
                    break
                self.update(ident, "PREPROCESSING")
                status, reason, image, road_id, confidence = "FAILED", None, None, None, None
                detections = []
                source_metadata = None
                image_id = uid()
                connection_failure = False
                try:
                    if remote:
                        self.update(ident, "DOWNLOADING")
                        content, source_metadata = download_frame(remote[0], upload, IMAGE_LIMIT, cancel)
                        if cancel.is_set():
                            break
                        self.update(ident, "PREPROCESSING")
                        image = prepare_image(BytesIO(content))
                        image.camera, image.heading = upload["camera"], upload["heading"]
                        image.captured_at = upload["capture_at"]
                    else:
                        image = prepare_image(self.uploads / upload)
                    if image.rejection:
                        status, reason = "REJECTED", image.rejection
                    elif area and image.camera and not contains(area["geometry"]["coordinates"][0], image.camera):
                        status, reason = "REJECTED", "Камера находилась за границей территории"
                    else:
                        self.update(ident, "INFERENCE")
                        detections = detector.predict(image.pixels)
                        self.update(ident, "GEO_MATCHING")
                        if remote:
                            road_id, confidence = upload["road_id"], upload["location_confidence"]
                        elif image.camera and area:
                            roads = self.db.nearby_roads(ident, image.camera)
                            road_id, confidence = match_road(image.camera, image.heading, roads)
                        status = "COMPLETED"
                    if image is not None:
                        preview = detector.cv2.cvtColor(image.pixels, detector.cv2.COLOR_RGB2BGR)
                        if max(image.width, image.height) > 1280:
                            ratio = 1280 / max(image.width, image.height)
                            preview = detector.cv2.resize(preview, (max(1, round(ratio * image.width)),
                                                                    max(1, round(ratio * image.height))))
                        success, preview_bytes = detector.cv2.imencode(".jpg", preview)
                        if success:
                            (self.previews / f"{image_id}.jpg").write_bytes(preview_bytes.tobytes())
                except (OSError, ValueError, RuntimeError, ProviderError) as exc:
                    if isinstance(exc, ProviderError) and exc.status in (401, 403, 429):
                        raise
                    if remote and temporary_failure(exc):
                        connection_failure = True
                        last_network_error = str(exc)
                    status, reason = "FAILED", str(exc) if isinstance(exc, (ValueError, ProviderError)) else "Снимок не удалось обработать"
                    detections = []
                with self.db.connect() as db:
                    db.execute(
                        """INSERT INTO analysis_images
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (image_id, ident, name, status, reason,
                         encode(image.camera) if image and image.camera else None, image.heading if image else None,
                         road_id, confidence, image.width if image else None, image.height if image else None,
                         image.captured_at if image else None, image.quality if image else None,
                         encode(source_metadata) if source_metadata else None,
                         upload["position_m"] if remote and road_id else None),
                    )
                    db.executemany("INSERT INTO detections VALUES (?,?,?,?,?)",
                                   ((uid(), image_id, d["class_name"], d["confidence"], encode(d["bbox"])) for d in detections))
                    db.execute(
                        """UPDATE analysis_runs SET processed_images=processed_images+1,
                           failed_images=failed_images+?, rejected_images=rejected_images+? WHERE id=?""",
                        (int(status == "FAILED"), int(status == "REJECTED"), ident),
                    )
                    if connection_failure:
                        db.execute("UPDATE analysis_runs SET coverage_limited=1 WHERE id=?", (ident,))
                consecutive_failures = consecutive_failures + 1 if connection_failure else 0
                if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                    break
            self.update(ident, "AGGREGATING")
            run = self.db.run(ident)
            final, error = ("CANCELLED", None) if cancel.is_set() else ("COMPLETED", None)
            if final == "COMPLETED" and last_network_error and run["processed_images"] == run["failed_images"] + run["rejected_images"]:
                final, error = "FAILED", last_network_error
            elif final == "COMPLETED" and consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                error = f"Загрузка оставшихся снимков остановлена. {last_network_error}"
            elif final == "COMPLETED" and run["failed_images"] == run["total_images"]:
                final, error = "FAILED", "Все снимки завершились ошибкой. Причины доступны в списке снимков."
        except (ValueError, ProviderError) as exc:
            error = str(exc)
        except Exception as exc:
            logging.error("Analysis worker: %s", type(exc).__name__)
        finally:
            try:
                if cancel.is_set():
                    final, error = "CANCELLED", None
                self.update(ident, final, error)
            finally:
                with self.guard:
                    if not remote:
                        for upload, _ in items:
                            (self.uploads / upload).unlink(missing_ok=True)
                    self.jobs.pop(ident, None)
                    self.running = None
