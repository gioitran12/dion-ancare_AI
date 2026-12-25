"""Pinned public research weights, cached atomically per file."""
import hashlib
import os
from pathlib import Path
import tempfile
import urllib.request
import zipfile

BASE = "https://download.openmmlab.com/mmpose/v1/projects/rtmposev1/onnx_sdk/"
FILES = {
    "det": ("yolox_tiny_8xb8-300e_humanart-6f3252f9.zip",
            "ceb11c07298f95c50d7c5abeb906d03340c85f23aa79e3e66966e7fb6c307250"),
    "pose": ("rtmpose-s_simcc-body7_pt-body7_420e-256x192-acd4a1ef_20230504.zip",
             "9aeb635b83f86aea45cf45d85798f7eba1a162de8e0d721c44e54fe5eebaf47d"),
}


def model_path(name):
    root = Path(os.environ.get("RTM_MODEL_DIR", "/models/rtmpose-s"))
    root.mkdir(parents=True, exist_ok=True)
    target = root / (name + ".onnx")
    archive, digest = FILES[name]
    if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() == digest:
        return str(target)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        download = Path(tmp) / "model.zip"
        urllib.request.urlretrieve(BASE + archive, download)
        with zipfile.ZipFile(download) as zipped:
            member, = [p for p in zipped.namelist() if p.endswith(".onnx")]
            content = zipped.read(member)
        if hashlib.sha256(content).hexdigest() != digest:
            raise ValueError("Unexpected model checksum")
        extracted = Path(tmp) / "model.onnx"
        extracted.write_bytes(content)
        extracted.replace(target)
    return str(target)
