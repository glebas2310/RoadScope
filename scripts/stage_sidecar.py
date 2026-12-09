"""Stage the installed CPython and ML dependencies for the Windows sidecar."""

from hashlib import file_digest
import json
from pathlib import Path
import shutil
import struct
import sys
import sysconfig


def stage(root, output):
    if sys.platform != "win32" or sys.version_info < (3, 11) or struct.calcsize("P") != 8:
        raise RuntimeError("Use Windows CPython 3.11+ x64 to build the sidecar.")
    config = json.loads((root / "backend/app/detector.json").read_text(encoding="utf-8"))
    weights = root / config["weights"]
    with weights.open("rb") as source:
        if file_digest(source, "sha256").hexdigest() != config["sha256"]:
            raise ValueError("Unexpected checkpoint SHA-256")
    python = Path(sys.base_prefix)
    packages = Path(sysconfig.get_path("purelib"))
    for module in ("ultralytics", "torch", "torchvision", "cv2", "numpy", "PIL"):
        if not (packages / module).is_dir():
            raise RuntimeError(f"Missing dependency {module} in {packages}")

    def copy(source, relative):
        target = output / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)

    def copy_tree(source, destination, ignore):
        shutil.copytree(source, output / destination, ignore=shutil.ignore_patterns(*ignore))

    output.mkdir(parents=True, exist_ok=False)
    copy(weights, weights.name)
    for relative in ("backend/app", "backend/migrations"):
        copy_tree(root / relative, relative, ("__pycache__", "*.pyc"))
    for relative in ("LICENSE", "scripts/verify_install.py"):
        copy(root / relative, relative)
    for item in python.iterdir():
        if item.is_file() and (item.suffix == ".dll" or item.name in {"python.exe", "LICENSE.txt"}):
            copy(item, f"runtime/{item.name}")
    for directory in ("DLLs", "Lib"):
        copy_tree(python / directory, f"runtime/{directory}", (
            "site-packages", "__pycache__", "test", "tests", "idlelib", "tkinter", "ensurepip",
        ))
    copy_tree(packages, "runtime/Lib/site-packages", (
        "__pycache__", "test", "tests", "include", "pip", "pip-*.dist-info",
        "_virtualenv.*", "*.pyc", "*.lib", "*.h", "*.hpp",
    ))
    pth = output / "runtime" / f"python{sys.version_info.major}{sys.version_info.minor}._pth"
    pth.write_text("..\nDLLs\nLib\nLib/site-packages\nimport site\n", encoding="ascii")


if __name__ == "__main__":
    stage(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
