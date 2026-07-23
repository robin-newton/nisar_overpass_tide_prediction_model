"""Configuration loading. All tunable parameters live in config.yaml, never in code."""

from __future__ import annotations

import datetime as dt
import pathlib

import yaml

__all__ = ["load"]

REQUIRED = ["site", "window", "tides", "overpasses", "constraints", "analysis", "output"]


def load(path: str | pathlib.Path = "config.yaml") -> dict:
    cfg = yaml.safe_load(pathlib.Path(path).read_text())
    missing = [k for k in REQUIRED if k not in cfg]
    if missing:
        raise KeyError(f"config.yaml is missing required sections: {missing}")

    cfg["window"]["start"] = _as_date(cfg["window"]["start"])
    cfg["window"]["end"] = _as_date(cfg["window"]["end"])
    if cfg["window"]["end"] <= cfg["window"]["start"]:
        raise ValueError("window.end must be after window.start")
    return cfg


def _as_date(v) -> dt.date:
    if isinstance(v, dt.date) and not isinstance(v, dt.datetime):
        return v
    if isinstance(v, dt.datetime):
        return v.date()
    return dt.date.fromisoformat(str(v))
