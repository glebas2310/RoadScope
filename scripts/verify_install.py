"""Verify that an installed distribution can initialize its real backend and assets."""

from pathlib import Path
import tempfile

from backend.app.server import Server
from backend.app.ml import Detector
import numpy as np


def main():
    from ssl import create_default_context

    create_default_context()
    with tempfile.TemporaryDirectory(prefix="RoadScope-check-") as directory:
        with Server(Path(directory), None) as service:
            status = service.api.dispatch("GET", ["health"], {}, {})
            if status["status"] != "ok":
                raise RuntimeError("RoadScope backend is unavailable")
            detector = Detector()
            detector.predict(np.full((320, 480, 3), 128, dtype=np.uint8))
            with service.api.db.connect() as db:
                if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise RuntimeError("RoadScope database initialization failed")
    print(f"RoadScope install verified ({detector.record()['name']}, {detector.device})")


if __name__ == "__main__":
    main()
