"""Provider registry. Every module in this folder that defines a Provider
subclass with a name is registered; so is anything another package declares
under the "datasetsearcher.providers" entry-point group. Adding a hub is
adding one file here."""
from __future__ import annotations

import importlib
import inspect
import pkgutil
from importlib.metadata import entry_points

from .base import Provider

_REGISTRY: dict[str, type[Provider]] = {}
_ERRORS: dict[str, str] = {}


def _add(cls) -> None:
    if inspect.isclass(cls) and issubclass(cls, Provider) and cls is not Provider and cls.name:
        _REGISTRY[cls.name] = cls


def _load() -> None:
    if _REGISTRY or _ERRORS:
        return
    for m in pkgutil.iter_modules(__path__):
        if m.name.startswith("_") or m.name == "base":
            continue
        try:
            mod = importlib.import_module(f"{__name__}.{m.name}")
        except Exception as e:  # a broken provider must not break the others
            _ERRORS[m.name] = f"{type(e).__name__}: {e}"
            continue
        for obj in vars(mod).values():
            if inspect.isclass(obj) and obj.__module__ == mod.__name__:
                _add(obj)
    try:
        for ep in entry_points(group="datasetsearcher.providers"):
            try:
                _add(ep.load())
            except Exception as e:
                _ERRORS[ep.name] = f"{type(e).__name__}: {e}"
    except TypeError:
        pass


def registry() -> dict[str, type[Provider]]:
    _load()
    return dict(sorted(_REGISTRY.items()))


def load_errors() -> dict[str, str]:
    _load()
    return dict(_ERRORS)
