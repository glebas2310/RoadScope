"""Fetch the published copy of samdutse.pt and verify it is byte-identical."""

import argparse
import os
import shutil
import tempfile
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

from backend.app.model_config import CONFIG, ROOT, checkpoint_digest


def fetch(model, directory):
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / model["weights"]
    if target.exists():
        if checkpoint_digest(target) != model["sha256"]:
            raise ValueError(f"Файл {target} уже существует с другой контрольной суммой.")
        return target
    fd, temporary = tempfile.mkstemp(dir=directory, prefix=".roadscope-", suffix=".download")
    source = Path(temporary)
    try:
        with os.fdopen(fd, "wb") as output, urlopen(model["weights_url"], timeout=90) as response:
            shutil.copyfileobj(response, output)
        if checkpoint_digest(source) != model["sha256"]:
            raise ValueError("Контрольная сумма не совпала с опубликованной.")
        # A hard link publishes the verified file atomically without overwriting another download.
        try:
            target.hardlink_to(source)
        except FileExistsError:
            if checkpoint_digest(target) != model["sha256"]:
                raise ValueError(f"Файл {target} уже существует с другой контрольной суммой.") from None
    finally:
        source.unlink(missing_ok=True)
    return target


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT)
    args = parser.parse_args()
    try:
        target = fetch(CONFIG, args.output)
    except (URLError, OSError, ValueError) as exc:
        parser.exit(1, f"Не удалось загрузить публичную модель. {exc}\n")
    print(target.resolve())


if __name__ == "__main__":
    main()
