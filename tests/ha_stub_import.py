"""Import integration modules without Home Assistant: every homeassistant.* (and
voluptuous / aiohttp) name becomes a permissive stub, and the modules other tests
put in sys.modules are restored afterwards.
"""
from __future__ import annotations

import importlib
import importlib.machinery
import sys
import types
from pathlib import Path

_DIR = Path(__file__).resolve().parents[1] / "custom_components" / "smartinghome"
_STUBBED = ("homeassistant", "voluptuous", "aiohttp")


class _AnyMeta(type):
    def __getattr__(cls, name):  # config_entries.ConfigFlow, dt_util.now, …
        if name.startswith("__"):
            raise AttributeError(name)
        return AnyHA


class AnyHA(metaclass=_AnyMeta):
    """Stand-in for any Home Assistant class / function."""

    def __init__(self, *args, **kwargs):
        pass

    def __init_subclass__(cls, **kwargs):  # class Flow(ConfigFlow, domain=...)
        super().__init_subclass__()

    def __class_getitem__(cls, item):  # DataUpdateCoordinator[dict[str, Any]]
        return cls

    def __call__(self, *args, **kwargs):
        return AnyHA()

    def __getattr__(self, name):
        return AnyHA()


class Marker:
    """vol.Required / vol.Optional — keeps the key and what the form pre-fills."""

    def __init__(self, key, default=None, description=None, **_kw):
        self.key = key
        self.default = default
        self.description = description
        self.required = False


class Required(Marker):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.required = True


class Schema:
    def __init__(self, schema=None, **_kw):
        self.schema = schema or {}


class CoordinatorEntity(AnyHA):
    """A class of its own: entities inherit from it and from a second Home Assistant class."""


class _StubModule(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        if name == "callback":
            return lambda func: func
        if name == "CoordinatorEntity":
            return CoordinatorEntity
        return AnyHA


def _is_stubbed(name: str) -> bool:
    return name.split(".")[0] in _STUBBED


class _Finder:
    def find_spec(self, name, path, target=None):
        return importlib.machinery.ModuleSpec(name, self, is_package=True) if _is_stubbed(name) else None

    def create_module(self, spec):
        mod = _StubModule(spec.name)
        mod.__path__ = []
        if spec.name == "voluptuous":
            mod.Required, mod.Optional, mod.Schema = Required, Marker, Schema
        return mod

    def exec_module(self, module):
        pass


def load(package: str, *modules: str) -> list[types.ModuleType]:
    """Import custom_components/smartinghome/<module>.py as <package>.<module>."""
    saved = {k: sys.modules.pop(k) for k in [k for k in sys.modules if _is_stubbed(k)]}
    finder = _Finder()
    sys.meta_path.insert(0, finder)
    pkg = types.ModuleType(package)
    pkg.__path__ = [str(_DIR)]
    sys.modules.setdefault(package, pkg)
    try:
        return [importlib.import_module(f"{package}.{m}") for m in modules]
    finally:
        sys.meta_path.remove(finder)
        for k in [k for k in sys.modules if _is_stubbed(k)]:
            del sys.modules[k]
        sys.modules.update(saved)
