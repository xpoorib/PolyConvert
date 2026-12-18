# PolyConvert Implementation Roadmap

This document records the engineering plan used to build PolyConvert.

**Status (2026-12-17): Phases 1–3 complete** — core engine + all ten
language adapters, 10×10 conversion matrix green.
**Phase 4** shipped as `convert/languages/detect/matrix/gui/version/
validate` (batch/directory conversion and GUI history still open).
**Phase 5** shipped as the pytest suite (benchmarks still open).
**Phase 6** shipped as README + LICENSE + CI workflow (remaining
guides/CHANGELOG still open).

## Phase 1 — Core engine skeleton
- Package layout, `pyproject.toml`, versioning.
- Diagnostics (errors / warnings / unsupported-construct reports with source spans).
- Token model + generic lexer infrastructure.
- Generic AST (parse tree) shared by language front-ends.
- PolyIR — the structured intermediate representation.
- Language registry + source language detection (extension + content heuristics).

## Phase 2 — Pipeline stages
- Semantic analysis: scope resolution, name classification, light type inference,
  constant folding, unsupported-construct detection.
- Transformation engine: normalization passes + stdlib/type mapping tables.
- Code generators (per target language) emitting deterministic formatted output.
- Validation engine: re-lex / re-parse output, structural sanity checks.
- Conversion report generator (human readable + JSON), compatibility scoring.
- Conversion history (local JSONL), dry-run mode, safe output handling.

## Phase 3B — Adapter expansion (user-requested, 2026-12-17)

Twenty-seven additional languages, built in five batches with the same
per-adapter contract (lexer → parser → shared AST → IR → generator,
full-matrix validation, one commit per batch/milestone):

1. **Systems**: C, C++, Rust, Go, Zig
2. **Scripting**: Ruby, Perl, R, Lua, Shell/Bash, PowerShell
3. **Mobile/general**: Kotlin, Swift, Dart, Objective-C, F#, VB.NET
4. **Functional**: Scala, Groovy, Haskell, Erlang, Elixir, OCaml
5. **Data/config**: YAML, TOML, XML, Markdown

## Phase 3 — Language adapters (in priority order)
1. Python  — reference front-end/back-end.
2. JavaScript — second reference adapter (enables JS↔Python, TS pipeline).
3. PHP     — enables PHP↔Python (flagship pair).
4. TypeScript — JS front-end + type annotation layer; TS→JS stripping, JS→TS.
5. JSON    — value-tree IR; JSON↔Python/JS literals.
6. Java    — class-oriented front-end.
7. C#      — Java↔C# mapping.
8. HTML    — tag-tree IR; HTML→JS DOM builder, HTML→HTML formatting.
9. CSS     — rule/declaration IR; CSS formatting, CSS→JS style objects.
10. SQL    — statement IR with dialect layer (SQLite / MySQL / PostgreSQL).

Each adapter implements: lexer, parser → generic AST, AST→IR lowering,
IR→source generator, type mapping, stdlib mapping, validation hooks,
unsupported-construct reporting.

## Phase 4 — Surfaces
- CLI: `convert`, `detect`, `languages`, `formats`, `validate`, `report`,
  `history`, `version`; recursive/batch/directory conversion, dry-run.
- Desktop GUI (Tkinter, stdlib-only): editor, detection, side-by-side compare,
  diagnostics, batch, history, offline settings.

## Phase 5 — Quality
- pytest suite: lexers, parsers, IR lowering, per-pair conversions (functions,
  classes, loops, conditions, exceptions, nesting), round-trip tests,
  invalid input, unsupported constructs, CLI end-to-end, security (path
  traversal, no source overwrite).
- Benchmarks for large files.

## Phase 6 — Release engineering
- Docs: README, INSTALLATION, ARCHITECTURE, SUPPORTED_LANGUAGES,
  CONVERSION_MATRIX, CLI_GUIDE, GUI_GUIDE, CONTRIBUTING, SECURITY, CHANGELOG.
- CI workflow, license, examples.

## Honest scope rules
- Only claim pairs that are covered by tests.
- Unsupported constructs are reported, never silently dropped.
- Semantics preserved where possible; limitations documented.
