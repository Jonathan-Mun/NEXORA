"""Adaptateur Python du Vision Agent (reçoit les captures/ROI du module C++)."""
from typing import Any


def plan_vision_rois(request_id: str, objective: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
    ctx = context or {}
    width = int(ctx.get("screen_width", 1920))
    height = int(ctx.get("screen_height", 1080))
    capture_ref = str(ctx.get("capture_ref", "/tmp/nexora_frame_001.png"))
    return {
        "request_id": request_id,
        "capture_ref": capture_ref,
        "screen": {"width": width, "height": height},
        "parallelizable": True,
        "objective": objective,
        "regions": [
            {"id": "roi_top", "label": "barre_navigation", "x": 0, "y": 0, "w": width, "h": min(120, height)},
            {"id": "roi_main", "label": "contenu_central", "x": 0, "y": min(120, height), "w": width, "h": max(1, height - 120)},
        ],
        "elements": [],
        "next_step_requires_new_capture": False,
    }
