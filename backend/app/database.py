from __future__ import annotations

import json
import math
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def uid():
    return uuid4().hex


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def decode_row(row, *fields):
    item = dict(row)
    for key in fields:
        if item[key] is not None:
            item[key] = json.loads(item[key])
    return item


class Database:
    def __init__(self, path: Path):
        self.path = path
        with self.connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            migrations = Path(__file__).resolve().parents[1] / "migrations"
            current = connection.execute("PRAGMA user_version").fetchone()[0]
            available = sorted(migrations.glob("[0-9][0-9][0-9]_*.sql"))
            if not available or current > len(available):
                raise RuntimeError("Версия БД несовместима с приложением.")
            for migration in available:
                version = int(migration.name.split("_", 1)[0])
                if version <= current:
                    continue
                if version != current + 1:
                    raise RuntimeError("Пропущена версия миграции БД.")
                script = migration.read_text(encoding="utf-8")
                connection.executescript(f"BEGIN IMMEDIATE;\n{script}\nPRAGMA user_version={version};\nCOMMIT;")
                current = version
            connection.execute(
                """UPDATE analysis_runs SET status='FAILED', finished_at=?, error_message=?
                   WHERE finished_at IS NULL""",
                (now(), "Прошлый запуск приложения был прерван. Сохранённые наблюдения доступны."),
            )

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path, timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def area(self, ident):
        with self.connect() as db:
            row = db.execute("SELECT * FROM areas WHERE id=?", (ident,)).fetchone()
            return decode_row(row, "geometry") if row else None

    def roads(self, ident, *, analysis=False):
        if analysis:
            query = """SELECT r.* FROM road_segments r JOIN analysis_segments a ON a.segment_id=r.id
                       WHERE a.analysis_id=? ORDER BY r.id"""
        else:
            query = """SELECT r.* FROM road_segments r JOIN area_segments a ON a.segment_id=r.id
                       WHERE a.area_id=? ORDER BY r.id"""
        with self.connect() as db:
            return [decode_row(row, "coordinates") for row in db.execute(query, (ident,))]

    def save_roads(self, area_id, roads):
        with self.connect() as db:
            db.execute("DELETE FROM area_segments WHERE area_id=?", (area_id,))
            for road in roads:
                row = {**road, "coordinates": encode(road["coordinates"])}
                db.execute(
                    """INSERT INTO road_segments VALUES (:id,:osm_way_id,:name,:highway_type,:coordinates,:length_m)
                       ON CONFLICT(id) DO UPDATE SET name=excluded.name, highway_type=excluded.highway_type""", row)
                db.execute("INSERT OR IGNORE INTO area_segments VALUES (?,?)", (area_id, road["id"]))

    def nearby_roads(self, run_id, camera):
        lon, lat = camera
        lat_delta = 30 / 111_000
        lon_delta = lat_delta / math.cos(math.radians(lat))
        with self.connect() as db:
            return [decode_row(row, "coordinates") for row in db.execute(
                """SELECT r.* FROM road_bounds b JOIN road_segments r ON r.rowid=b.row_id
                   JOIN analysis_segments a ON a.segment_id=r.id WHERE a.analysis_id=?
                   AND b.west<=? AND b.east>=? AND b.south<=? AND b.north>=?""",
                (run_id, lon + lon_delta, lon - lon_delta, lat + lat_delta, lat - lat_delta))]

    def run(self, ident):
        with self.connect() as db:
            row = db.execute("SELECT * FROM analysis_runs WHERE id=?", (ident,)).fetchone()
            return decode_row(row, "area_geojson", "model_snapshot") if row else None

    def results(self, ident):
        with self.connect() as db:
            images = [decode_row(row, "camera", "source_metadata") for row in db.execute(
                "SELECT * FROM analysis_images WHERE analysis_id=? ORDER BY rowid", (ident,))]
            detections = [decode_row(row, "bbox", "camera") for row in db.execute(
                """SELECT d.*, i.name AS image_name, i.camera, i.road_segment_id, i.location_confidence,
                          f.review_status FROM detections d
                   JOIN analysis_images i ON d.image_id=i.id
                   LEFT JOIN review_feedback f ON f.detection_id=d.id
                   WHERE i.analysis_id=? ORDER BY i.rowid, d.confidence DESC""", (ident,))]
        return images, detections
