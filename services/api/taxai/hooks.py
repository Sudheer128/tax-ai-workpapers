"""In-process domain events so modules react to each other without direct imports.

Example: the checklist module seeds items on `engagement_created`; workpapers
recompute on `recon_completed`. Listeners run inside the caller's transaction.
"""
from collections import defaultdict
from collections.abc import Callable

_listeners: dict[str, list[Callable]] = defaultdict(list)


def on(event: str):
    def deco(fn):
        _listeners[event].append(fn)
        return fn
    return deco


def fire(event: str, *args, **kwargs) -> None:
    from taxai.registry import import_all
    import_all()  # listeners live in feature modules' hooks.py
    for fn in _listeners[event]:
        fn(*args, **kwargs)
