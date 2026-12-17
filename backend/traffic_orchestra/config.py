"""Runtime settings from environment variables (prefix TO_). All limits are configurable."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _env(name: str, default: str) -> str:
    return os.environ.get(f"TO_{name}", default)


@dataclass(frozen=True)
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(_env("DATA_DIR", str(PROJECT_ROOT / "data"))).resolve())
    models_dir: Path = field(default_factory=lambda: Path(_env("MODELS_DIR", str(PROJECT_ROOT / "models"))).resolve())
    frontend_dir: Path = field(default_factory=lambda: Path(_env("FRONTEND_DIR", str(PROJECT_ROOT / "frontend" / "out"))).resolve())
    max_upload_mb: int = field(default_factory=lambda: int(_env("MAX_UPLOAD_MB", "500")))
    max_duration_s: float = field(default_factory=lambda: float(_env("MAX_DURATION_S", "60")))
    max_source_side: int = field(default_factory=lambda: int(_env("MAX_SOURCE_SIDE", "3840")))
    max_decoded_frames: int = field(default_factory=lambda: int(_env("MAX_DECODED_FRAMES", "3600")))
    min_free_disk_mb: int = field(default_factory=lambda: int(_env("MIN_FREE_DISK_MB", "1024")))
    device: str = field(default_factory=lambda: _env("DEVICE", "auto"))  # auto | cpu | cuda
    host: str = field(default_factory=lambda: _env("HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(_env("PORT", "8000")))
    embedded_worker: bool = field(default_factory=lambda: _env("EMBEDDED_WORKER", "1") == "1")

    @property
    def jobs_dir(self) -> Path:
        return self.data_dir / "jobs"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "traffic_orchestra.sqlite3"


def get_settings() -> Settings:
    s = Settings()
    s.jobs_dir.mkdir(parents=True, exist_ok=True)
    s.models_dir.mkdir(parents=True, exist_ok=True)
    # RF-DETR resolves its weight cache from RF_HOME; keep weights inside the project unless overridden.
    os.environ.setdefault("RF_HOME", str(s.models_dir))
    return s
