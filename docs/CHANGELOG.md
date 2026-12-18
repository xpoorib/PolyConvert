# Changelog

## 0.1.0 — 2026-12-17

Initial release.

* Core pipeline: diagnostics with spans, generic AST, PolyIR, stdlib
  canonicalisation, constant folding, semantics, generators, re-parse
  validation, scoring (100 − 8×unsupported − 2×warnings).
* Ten adapters: Python, JavaScript, TypeScript, PHP, JSON, HTML, CSS,
  Java, C#, SQL — full 10×10 conversion matrix passing with zero errors.
* CLI: `convert`, `detect`, `languages`, `matrix`, `validate`,
  `version`, `gui` (exit codes 0/1/2; `--json` / `--report`).
* Tkinter GUI: side-by-side editor, auto-detect, debounced convert,
  diagnostics popup; graceful fallback without tkinter.
* pytest suite (53 tests) + GitHub Actions CI (Python 3.10–3.12,
  Node-based JS output check, CLI smoke test).
