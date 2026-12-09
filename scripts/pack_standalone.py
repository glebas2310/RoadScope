"""Package RoadScope, its exact checkpoint and an installed Windows ML runtime."""

from hashlib import file_digest
import json
from pathlib import Path
import sys
import sysconfig
from zipfile import ZIP_DEFLATED, ZipFile


def pack(root, python, launcher, output):
    config = json.loads((root / "backend/app/detector.json").read_text(encoding="utf-8"))
    weights = root / config["weights"]
    with weights.open("rb") as source:
        if file_digest(source, "sha256").hexdigest() != config["sha256"]:
            raise ValueError("Unexpected checkpoint SHA-256")
    packages = Path(sysconfig.get_path("purelib"))
    for module in ("ultralytics", "torch", "torchvision", "cv2", "numpy", "PIL"):
        if not (packages / module).is_dir():
            raise RuntimeError(f"Missing dependency {module} in {packages}")

    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        archive.write(launcher, "RoadScope.exe")
        archive.write(weights, weights.name)
        for relative in ("backend/app", "backend/migrations", "desktop/ui"):
            for item in sorted((root / relative).glob("*")):
                if item.is_file():
                    archive.write(item, item.relative_to(root).as_posix())
        for relative in ("README.md", "scripts/verify_install.py"):
            archive.write(root / relative, relative)
        if (root / "LICENSE").is_file():
            archive.write(root / "LICENSE", "LICENSE")
        for item in sorted(python.iterdir()):
            if item.is_file() and (item.suffix == ".dll" or item.name in {"python.exe", "LICENSE.txt"}):
                archive.write(item, f"runtime/{item.name}")
        for directory in ("DLLs", "Lib"):
            for item in sorted((python / directory).rglob("*")):
                relative = item.relative_to(python)
                if item.is_file() and not {
                    "site-packages", "__pycache__", "test", "tests", "idlelib", "tkinter", "ensurepip",
                }.intersection(relative.parts):
                    archive.write(item, f"runtime/{relative.as_posix()}")
        for item in sorted(packages.rglob("*")):
            relative = item.relative_to(packages)
            if not item.is_file():
                continue
            if {"__pycache__", "test", "tests", "include"}.intersection(relative.parts):
                continue
            if relative.parts[0].startswith(("pip", "_virtualenv")) or item.suffix in {".pyc", ".lib", ".h", ".hpp"}:
                continue
            archive.write(item, f"runtime/Lib/site-packages/{relative.as_posix()}")


if __name__ == "__main__":
    pack(*(Path(argument) for argument in sys.argv[1:]))
