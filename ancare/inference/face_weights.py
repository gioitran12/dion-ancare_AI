"""Pinned Apache-2.0 OpenCV Zoo face detection (YuNet) & recognition (SFace) weights."""
import hashlib
import os
from pathlib import Path
import tempfile
import urllib.request

MODELS = {
    "yunet": (
        "face_detection_yunet_2023mar.onnx",
        "https://huggingface.co/opencv/face_detection_yunet/resolve/main/face_detection_yunet_2023mar.onnx",
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    ),
    "sface": (
        "face_recognition_sface_2021dec.onnx",
        "https://huggingface.co/opencv/face_recognition_sface/resolve/main/face_recognition_sface_2021dec.onnx",
        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
    ),
}


def face_model_path(name: str) -> str:
    root = Path(os.environ.get("FACE_MODEL_DIR", "/models/face"))
    root.mkdir(parents=True, exist_ok=True)
    filename, url, digest = MODELS[name]
    target = root / filename
    if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() == digest:
        return str(target)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        download = Path(tmp) / filename
        urllib.request.urlretrieve(url, download)
        content = download.read_bytes()
        if hashlib.sha256(content).hexdigest() != digest:
            raise ValueError(f"Unexpected checksum for face model {name}")
        download.replace(target)
    return str(target)
