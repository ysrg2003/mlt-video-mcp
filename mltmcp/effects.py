"""Unified effect vocabulary, mapped to MLT services and (a subset) to ffmpeg filters."""
from __future__ import annotations

# name -> description, params with defaults, MLT mapping, fallback support
EFFECTS: dict[str, dict] = {
    "brightness": {"doc": "Brightness offset, -1..1 (0 = unchanged).", "params": {"level": 0.0}, "fallback": True},
    "contrast": {"doc": "Contrast 0..4 (1 = unchanged).", "params": {"level": 1.0}, "fallback": True},
    "saturation": {"doc": "Saturation 0..3 (1 = unchanged, 0 = grayscale).", "params": {"level": 1.0}, "fallback": True},
    "gamma": {"doc": "Gamma 0.1..10 (1 = unchanged).", "params": {"level": 1.0}, "fallback": True},
    "grayscale": {"doc": "Black and white.", "params": {}, "fallback": True},
    "blur": {"doc": "Gaussian blur, sigma in pixels.", "params": {"sigma": 5.0}, "fallback": True},
    "sharpen": {"doc": "Unsharp mask, amount 0..5.", "params": {"amount": 1.0}, "fallback": True},
    "vignette": {"doc": "Dark vignette.", "params": {}, "fallback": True},
    "flip": {"doc": "Mirror horizontally (axis=h) or vertically (axis=v).", "params": {"axis": "h"}, "fallback": True},
    "rotate": {"doc": "Rotate by degrees (any angle; 90 steps are lossless).", "params": {"degrees": 90.0}, "fallback": True},
    "crop": {"doc": "Crop pixels from each edge.", "params": {"left": 0, "right": 0, "top": 0, "bottom": 0}, "fallback": True},
    "chroma_key": {"doc": "Green screen. color as hex, similarity 0..1.", "params": {"color": "#00ff00", "similarity": 0.3}, "fallback": True},
    "fade_in": {"doc": "Fade in from black/silence over `duration` seconds.", "params": {"duration": 1.0}, "fallback": True},
    "fade_out": {"doc": "Fade out to black/silence over `duration` seconds.", "params": {"duration": 1.0}, "fallback": True},
    "volume": {"doc": "Audio gain multiplier (1 = unchanged, 0 = mute).", "params": {"gain": 1.0}, "fallback": True},
    "raw": {"doc": "Any MLT service by name with its own properties (melt renderer only). Use list_mlt_services/mlt_service_params.",
            "params": {"service": "", "properties": {}}, "fallback": False},
}

# Curated catalog used when melt is not installed (melt -query is used when it is).
STATIC_MLT_FILTERS = [
    "brightness", "volume", "crop", "affine", "charcoal", "greyscale", "invert", "mirror", "rotate", "sepia",
    "sox", "lift_gamma_gain", "luma", "mask_start", "box_blur", "dynamictext", "subtitle", "loudness",
    "avfilter.eq", "avfilter.gblur", "avfilter.hue", "avfilter.unsharp", "avfilter.vignette", "chroma", "panner",
]
STATIC_MLT_TRANSITIONS = ["luma", "mix", "qtblend", "composite", "affine", "matte", "region", "mask_start"]
STATIC_MLT_PRODUCERS = ["color", "qtext", "pango", "qimage", "avformat", "colour", "count", "noise", "timewarp", "tone"]

TRANSITIONS = {
    "dissolve": {"mlt": "luma", "fallback": True, "doc": "Cross dissolve."},
    "wipe_left": {"mlt": "luma", "fallback": False, "doc": "Wipe from the left (luma gradient)."},
    "wipe_right": {"mlt": "luma", "fallback": False, "doc": "Wipe from the right."},
    "wipe_up": {"mlt": "luma", "fallback": False, "doc": "Wipe upward."},
    "wipe_down": {"mlt": "luma", "fallback": False, "doc": "Wipe downward."},
    "fade_black": {"mlt": "luma", "fallback": False, "doc": "Dip through black."},
}

EFFECT_NAMES = sorted(EFFECTS)


def validate_effect(name: str, params: dict) -> dict:
    from .model import ProjectError
    if name not in EFFECTS:
        raise ProjectError(f"unknown effect {name!r}; choose from {EFFECT_NAMES}")
    spec = EFFECTS[name]["params"]
    out = dict(spec)
    for k, v in (params or {}).items():
        if k not in spec:
            raise ProjectError(f"effect {name!r} has no parameter {k!r}; valid: {sorted(spec)}")
        out[k] = v
    if name == "raw" and not out["service"]:
        raise ProjectError("raw effect needs params.service (an MLT service name)")
    return out
