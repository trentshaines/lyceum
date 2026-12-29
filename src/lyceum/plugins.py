"""Zero-dependency plugin registry via Python importlib.metadata.entry_points.

Third-party packages can extend lyceum without forking core by registering:
  [project.entry-points."lyceum.schedulers"]
  my_scheduler = "my_pkg:MyScheduler"

  [project.entry-points."lyceum.renderers"]
  my_renderer = "my_pkg:MyRenderer"
"""
from __future__ import annotations

import importlib.metadata
from typing import Any


SCHEDULER_GROUP = "lyceum.schedulers"
RENDERER_GROUP = "lyceum.renderers"


def discover_plugins(group: str) -> dict[str, Any]:
    """Discover registered entry points for a plugin group."""
    found: dict[str, Any] = {}
    try:
        eps = importlib.metadata.entry_points(group=group)
    except TypeError:
        eps = importlib.metadata.entry_points().get(group, [])  # pragma: no cover
    for ep in eps:
        found[ep.name] = ep
    return found


def load_plugin(group: str, name: str, builtins: dict[str, Any]) -> Any:
    """Resolve a plugin by name from builtins first, then installed entry_points."""
    if name in builtins:
        obj = builtins[name]
        return obj() if callable(obj) else obj
    eps = discover_plugins(group)
    if name in eps:
        loaded = eps[name].load()
        return loaded() if callable(loaded) else loaded
    available = sorted(set(builtins) | set(eps))
    raise KeyError(f"Unknown plugin '{name}' in {group}. Available: {', '.join(available)}")
