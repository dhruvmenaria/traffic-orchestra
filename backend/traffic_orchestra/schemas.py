"""Pydantic models for job configuration and API payloads."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from .geometry import Segment, polygon_is_simple_enough

NormPoint = tuple[float, float]

# COCO-91 category ids used by the pretrained RF-DETR checkpoints (verified in rfdetr/assets/coco_classes.py).
COCO_VEHICLE_CLASSES: dict[int, str] = {3: "car", 4: "motorcycle", 6: "bus", 8: "truck"}
COCO_BICYCLE = {2: "bicycle"}
CLASS_ORDER = ["car", "motorcycle", "bus", "truck", "bicycle"]


def _check_norm(p: NormPoint) -> NormPoint:
    x, y = float(p[0]), float(p[1])
    if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
        raise ValueError("points must be normalised to [0, 1]")
    return (x, y)


class LineConfig(BaseModel):
    """Finite counting line in normalised working-frame coordinates.

    Direction "a" = crossing from the negative to the positive side of A->B (the side the normal
    n = rot+90(B-A) points to in a y-down image). Direction "b" is the reverse. The editor draws
    both arrows so the user can see which is which.
    """

    a: NormPoint
    b: NormPoint
    label_a: str = Field("Direction A", min_length=1, max_length=40)
    label_b: str = Field("Direction B", min_length=1, max_length=40)

    @field_validator("a", "b")
    @classmethod
    def _norm(cls, v: NormPoint) -> NormPoint:
        return _check_norm(v)

    @model_validator(mode="after")
    def _non_degenerate(self) -> "LineConfig":
        if Segment(self.a, self.b).length < 0.02:
            raise ValueError("counting line is too short (min 2% of the frame)")
        return self


class AnalysisConfig(BaseModel):
    line: LineConfig
    region: list[NormPoint] | None = Field(None, description="Optional region-of-interest polygon (normalised).")
    exclusions: list[list[NormPoint]] = Field(
        default_factory=list,
        description="Optional exclusion zones (normalised polygons), e.g. signs, footpaths or parking you do not want "
                    "measured. A track is out of scope in a frame when its anchor lies inside any zone.")
    confidence: float = Field(0.30, ge=0.05, le=0.95, description="Minimum detector score passed to the tracker.")
    detector_resolution: Literal[384, 512, 576] = 384
    working_max_side: Literal[640, 960, 1280, 1920] = 1280
    max_fps: float = Field(30.0, ge=5.0, le=60.0)
    include_bicycle: bool = False
    stationary_threshold_s: float = Field(3.0, ge=0.5, le=120.0)
    stationary_window_s: float = Field(1.0, ge=0.3, le=10.0)
    stationary_motion_ratio: float = Field(
        0.08, gt=0.0, le=1.0,
        description="Max smoothed anchor displacement over the window, as a fraction of box height.",
    )
    crossing_deadband_frac: float = Field(0.006, ge=0.0, le=0.05, description="Deadband half-width / frame diagonal.")
    crossing_confirm_s: float = Field(0.10, ge=0.0, le=2.0)
    compensate_camera_motion: bool = Field(
        True, description="Estimate global camera motion and use scene coordinates for the stationary estimate.")

    @field_validator("exclusions")
    @classmethod
    def _exclusions(cls, v: list[list[NormPoint]] | None) -> list[list[NormPoint]]:
        zones = []
        for z in v or []:
            pts = [_check_norm(p) for p in z]
            if len(pts) > 64 or not polygon_is_simple_enough(pts):
                raise ValueError("each exclusion zone must be a polygon with 3-64 points and non-zero area")
            zones.append(pts)
        if len(zones) > 16:
            raise ValueError("at most 16 exclusion zones")
        return zones

    @field_validator("region")
    @classmethod
    def _region(cls, v: list[NormPoint] | None) -> list[NormPoint] | None:
        if v is None or len(v) == 0:
            return None
        pts = [_check_norm(p) for p in v]
        if len(pts) > 64 or not polygon_is_simple_enough(pts):
            raise ValueError("region must be a polygon with 3-64 points and non-zero area")
        return pts


class TrackerParams(BaseModel):
    """ByteTrack parameters. Tuned once on real footage (see RESEARCH.md); recorded in every manifest."""

    lost_track_buffer: int = 30  # in 30-FPS frame units; trackers scales by frame_rate -> ~1.0 s
    track_activation_threshold: float = 0.50
    high_conf_det_threshold: float = 0.50
    minimum_consecutive_frames: int = 2
    minimum_iou_threshold: float = 0.10


class RenderConfig(BaseModel):
    boxes: bool = True
    labels: bool = True
    trails: bool = True
    line: bool = True
    region: bool = True
    heatmap: bool = False
    trail_seconds: float = Field(1.5, ge=0.2, le=10.0)


class JobCreate(BaseModel):
    analysis: AnalysisConfig
    render: RenderConfig = RenderConfig()


class ReanalyseRequest(BaseModel):
    analysis: AnalysisConfig
    render: RenderConfig = RenderConfig()


class RerenderRequest(BaseModel):
    render: RenderConfig
