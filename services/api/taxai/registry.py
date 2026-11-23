"""Auto-discovery so feature modules plug in without editing shared files.

Inside any `taxai/<feature>/` package:
- `models.py`  tables (imported before schema creation; firm_id tables get RLS automatically)
- `api.py`     exposes `router`, mounted under /v1
- `jobs.py`    job handlers via `@taxai.jobs.handler("kind")`
- `hooks.py`   domain-event listeners via `@taxai.hooks.on("event")`
- `stages.py`  document pipeline stages via `@taxai.pipeline.stage(order, name)`
"""
import importlib
import pkgutil

import taxai

PLUGIN_LEAVES = ("models", "jobs", "hooks", "stages")
_imported = False


def _walk(leaves: tuple[str, ...]) -> list:
    mods = []
    for info in pkgutil.walk_packages(taxai.__path__, prefix="taxai."):
        if info.name.rsplit(".", 1)[-1] in leaves:
            mods.append(importlib.import_module(info.name))
    return mods


def import_all() -> None:
    global _imported
    if not _imported:
        _walk(PLUGIN_LEAVES)
        _imported = True


# Backwards-compatible names used by core modules.
import_all_models = import_all
import_all_jobs = import_all


def routers() -> list:
    import_all()
    return [m.router for m in _walk(("api",)) if hasattr(m, "router")]
