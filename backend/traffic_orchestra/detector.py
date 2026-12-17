"""Detector abstraction. The only module that imports rfdetr / torch.

RF-DETR facts verified against rfdetr 1.13.2 source (see RESEARCH.md):
* ``predict`` expects RGB numpy arrays; it stretch-resizes to ``shape`` (no letterbox) and rescales the
  normalised boxes back to the input image size, so returned ``xyxy`` are pixels of the frame we pass.
* Pretrained COCO checkpoints return COCO-91 category ids (car=3, motorcycle=4, bus=6, truck=8, bicycle=2).
* ``threshold`` keeps detections whose score EXCEEDS the value.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Protocol

import numpy as np
import supervision as sv

log = logging.getLogger(__name__)


class ModelUnavailable(Exception):
    """Weights missing / download failed / model failed to load."""


class Detector(Protocol):
    name: str

    def detect(self, frame_bgr: np.ndarray, threshold: float, class_ids: list[int], resolution: int) -> sv.Detections: ...

    def describe(self) -> dict: ...


@dataclass
class _LoadInfo:
    load_s: float
    device: str
    checkpoint: str
    checkpoint_md5: str | None


class RFDETRNanoDetector:
    name = "RF-DETR Nano (COCO, Apache-2.0)"

    def __init__(self, device: str = "auto"):
        import torch  # local import keeps the API process light

        if device == "auto":
            device = "cuda" if torch.cuda.is_available() else "cpu"
        if device.startswith("cuda") and not torch.cuda.is_available():
            log.warning("CUDA requested but unavailable; falling back to CPU")
            device = "cpu"
        t0 = time.perf_counter()
        try:
            from rfdetr import RFDETRNano
            from rfdetr.assets.model_weights import ModelWeights, get_model_cache_dir  # type: ignore[attr-defined]

            self._model = RFDETRNano(device=device)
        except Exception as exc:  # network errors, MD5 mismatch, corrupt checkpoint, OOM...
            raise ModelUnavailable(
                f"RF-DETR Nano could not be loaded ({type(exc).__name__}: {str(exc)[:300]}). "
                "The first run downloads ~349 MB of weights from repo.roboflow.com; check the network, "
                "or place rf-detr-nano.pth in the models directory."
            ) from exc
        md5 = None
        try:
            md5 = ModelWeights.get_md5("rf-detr-nano.pth")
        except Exception:  # pragma: no cover - API detail, informational only
            pass
        import os

        self.info = _LoadInfo(
            load_s=time.perf_counter() - t0,
            device=device,
            checkpoint=os.path.join(get_model_cache_dir(), "rf-detr-nano.pth"),
            checkpoint_md5=md5,
        )
        self._torch_version = torch.__version__
        self._gpu = torch.cuda.get_device_name(0) if device.startswith("cuda") else None

    def detect(self, frame_bgr: np.ndarray, threshold: float, class_ids: list[int], resolution: int) -> sv.Detections:
        rgb = frame_bgr[:, :, ::-1]
        det = self._model.predict(np.ascontiguousarray(rgb), threshold=threshold, shape=(resolution, resolution),
                                  include_source_image=False)
        if len(det) == 0:
            return det
        keep = np.isin(det.class_id, class_ids)
        det = det[keep]
        h, w = frame_bgr.shape[:2]
        det.xyxy = np.clip(det.xyxy, [0, 0, 0, 0], [w, h, w, h]).astype(np.float32)
        return det

    def describe(self) -> dict:
        from importlib.metadata import version

        return {
            "detector": self.name,
            "package": f"rfdetr {version('rfdetr')}",
            "checkpoint": "rf-detr-nano.pth (COCO-pretrained)",
            "checkpoint_md5": self.info.checkpoint_md5,
            "weights_licence": "Apache-2.0 (per rf-detr README; Nano/Small/Medium/Large)",
            "device": self.info.device,
            "gpu": self._gpu,
            "torch": self._torch_version,
            "load_seconds": round(self.info.load_s, 2),
        }
