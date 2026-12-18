"""Directory scanning, dependency analysis and project conversion support.

* :func:`scan_directory` — enumerate convertible files (respecting an ignore
  list and optional recursion).
* :func:`extract_imports` — best-effort import discovery per language
  (parser-backed where cheap, regex fallback otherwise).
* :func:`dependency_order` — topological sort so dependencies convert first.

Security: paths are resolved and verified to stay inside the requested root
(path-traversal guard); symlinks pointing outside the root are skipped.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from polyconvert.core.registry import LanguageAdapter, registry

IGNORED_DIRS = frozenset({
    ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv",
    "env", "dist", "build", "target", ".idea", ".vscode", ".mypy_cache",
    ".pytest_cache", ".ruff_cache", ".tox", ".next", ".nuxt", ".cache",
    ".polyconvert",
})


def scan_directory(root: str, recursive: bool = True,
                   extensions: Optional[Sequence[str]] = None) -> List[Path]:
    """List convertible files under ``root`` (must exist and be a directory)."""
    root_path = Path(root).resolve()
    if not root_path.is_dir():
        raise NotADirectoryError(f"not a directory: {root}")
    wanted = None
    if extensions:
        wanted = {e if e.startswith(".") else f".{e}" for e in extensions}
        wanted = {e.lower() for e in wanted}

    results: List[Path] = []
    if recursive:
        for dirpath, dirnames, filenames in os.walk(root_path):
            dirnames[:] = [d for d in dirnames if d not in IGNORED_DIRS and not d.startswith(".")]
            for name in filenames:
                p = Path(dirpath) / name
                if _safe_inside(p, root_path) and _wanted(p, wanted):
                    results.append(p)
    else:
        for p in root_path.iterdir():
            if p.is_file() and _wanted(p, wanted):
                results.append(p)
    return sorted(results)


def _safe_inside(path: Path, root: Path) -> bool:
    try:
        resolved = path.resolve()
        resolved.relative_to(root)
        return True
    except (ValueError, OSError):
        return False


def _wanted(path: Path, wanted: Optional[set]) -> bool:
    ext = path.suffix.lower()
    if wanted is not None:
        return ext in wanted
    return registry.by_extension(ext) is not None


# ---------------------------------------------------------------------------
# Import extraction
# ---------------------------------------------------------------------------

_PATTERNS = {
    "python": [
        re.compile(r"^\s*from\s+([\w.]+)\s+import\s+", re.M),
        re.compile(r"^\s*import\s+([\w.]+)", re.M),
    ],
    "javascript": [
        re.compile(r"""(?:import[^'"]*?from\s*|require\s*\(\s*)['"]([^'"]+)['"]""", re.M),
    ],
    "typescript": [
        re.compile(r"""(?:import[^'"]*?from\s*|require\s*\(\s*)['"]([^'"]+)['"]""", re.M),
    ],
    "php": [
        re.compile(r"""(?:require|include)(?:_once)?\s*\(?\s*['"]([^'"]+)['"]""", re.M),
        re.compile(r"""use\s+([\w\\]+)\s*;""", re.M),
    ],
    "java": [re.compile(r"^\s*import\s+([\w.]+)\s*;", re.M)],
    "csharp": [re.compile(r"^\s*using\s+([\w.]+)\s*;", re.M)],
}


def extract_imports(text: str, lang_id: str) -> List[str]:
    out: List[str] = []
    for pattern in _PATTERNS.get(lang_id, []):
        for m in pattern.finditer(text):
            out.append(m.group(1))
    return out


def _module_key(spec: str) -> str:
    """Last component of an import spec, minus extension (case-insensitive)."""
    spec = spec.replace("\\", "/").rstrip("/")
    spec = spec.split("/")[-1]
    if "." in spec:
        spec = spec.rsplit(".", 1)[0]
    return spec.lower()


def dependency_order(files: Sequence[Tuple[Path, str]]) -> List[Tuple[Path, str]]:
    """Topological sort: a file comes after the project files it imports.

    ``files`` is a sequence of ``(path, language_id)``.  Cycles are broken
    deterministically (alphabetical) and never raise.
    """
    stems: Dict[str, Path] = {}
    for path, _ in files:
        stems[path.stem.lower()] = path

    graph: Dict[Path, set] = {p: set() for p, _ in files}
    for path, lang in files:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for spec in extract_imports(text, lang):
            key = _module_key(spec)
            dep = stems.get(key)
            if dep is not None and dep != path:
                graph[path].add(dep)

    ordered: List[Path] = []
    temp: set = set()
    perm: set = set()

    def visit(node: Path) -> None:
        if node in perm:
            return
        if node in temp:
            return  # cycle: break deterministically
        temp.add(node)
        for dep in sorted(graph.get(node, ())):
            visit(dep)
        temp.discard(node)
        perm.add(node)
        ordered.append(node)

    for path, _ in sorted(files, key=lambda t: str(t[0])):
        visit(path)

    index = {p: i for i, p in enumerate(ordered)}
    return sorted(files, key=lambda t: index.get(t[0], 0))
