"""PolyConvert language plugins.

Importing this package registers every built-in language adapter with the
global registry.  Third-party adapters can call
``polyconvert.core.registry.register_language`` directly.
"""

from __future__ import annotations

from polyconvert.core.registry import registry

_registered = False
#: module -> import error, populated when an optional adapter fails to import.
#: The test-suite asserts this is empty for a healthy installation.
import_errors: dict = {}

_BUILTIN_MODULES = (
    ("python", "polyconvert.languages.python"),
    ("javascript", "polyconvert.languages.javascript"),
    ("php", "polyconvert.languages.php"),
    ("typescript", "polyconvert.languages.typescript"),
    ("json", "polyconvert.languages.jsonlang"),
    ("java", "polyconvert.languages.java"),
    ("csharp", "polyconvert.languages.csharp"),
    ("html", "polyconvert.languages.html"),
    ("css", "polyconvert.languages.css"),
    ("sql", "polyconvert.languages.sql"),
    ("c", "polyconvert.languages.c"),
)


def register_builtin_languages() -> None:
    global _registered
    if _registered:
        return
    import importlib
    for lang_id, module_name in _BUILTIN_MODULES:
        if lang_id in registry.ids():
            continue
        try:
            mod = importlib.import_module(module_name)
        except Exception as exc:  # pragma: no cover - surfaced by the test-suite
            import_errors[lang_id] = f"{type(exc).__name__}: {exc}"
            continue
        if not hasattr(mod, "adapter"):
            import_errors[lang_id] = "module has no 'adapter' attribute"
            continue
        registry.register(mod.adapter)
    _registered = True


register_builtin_languages()
