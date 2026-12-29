"""Locate bundled policies, skills, and templates in dev or installed mode."""
from __future__ import annotations

import importlib.resources
from pathlib import Path


def _repo_root() -> Path | None:
    # src/lyceum/assets.py -> repo root is 3 levels up
    candidate = Path(__file__).resolve().parents[2]
    if (candidate / "policies").is_dir() and (candidate / "skills").is_dir():
        return candidate
    return None


def asset_dir(kind: str) -> Path:
    """Return path to one of 'policies', 'skills', or 'templates'."""
    if kind not in {"policies", "skills", "templates"}:
        raise ValueError(f"Unknown asset kind: {kind}")
    root = _repo_root()
    if root is not None:
        return root / kind
    # Installed wheel layout: <site-packages>/lyceum/_{kind}
    pkg_dir = Path(__file__).resolve().parent / f"_{kind}"
    if pkg_dir.is_dir():
        return pkg_dir
    pkg = f"lyceum._{kind}"
    ref = importlib.resources.files(pkg)
    return Path(ref._paths[0]) if hasattr(ref, "_paths") else Path(str(ref))
