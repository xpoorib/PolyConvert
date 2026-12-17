# PolyConvert

Offline, deterministic source-code conversion between ten languages —
no AI, no network, no surprises. One shared core (lexer/parser → generic
AST → PolyIR → generator → re-parse validation) with one adapter per
language.

```
polyconvert convert app.py -t javascript -o app.js
```

## Supported languages

| | Language | Extensions | Notes |
|---|---|---|---|
| 1 | Python | `.py .pyw` | reference front-end/back-end |
| 2 | JavaScript | `.js .mjs .cjs .jsx` | |
| 3 | TypeScript | `.ts .tsx .mts .cts` | JS front-end + type erasure |
| 4 | PHP | `.php .phtml …` | `::`, `instanceof`, raw-markup mode |
| 5 | JSON | `.json .jsonl …` | value-tree IR, data round-trip |
| 6 | HTML | `.html .htm …` | tag tree, raw-markup passthrough |
| 7 | CSS | `.css .scss …` | rule/declaration IR |
| 8 | Java | `.java` | classes, generics (erased), lambdas |
| 9 | C# | `.cs .csx` | interpolated strings, properties, `foreach` |
| 10 | SQL | `.sql` | DDL/DML, `CASE`, `IN`/`LIKE`/`BETWEEN` |

Every ordered pair is covered by the test matrix: **10×10 conversions,
all passing with zero errors** (`polyconvert matrix`).

## Install

```sh
pip install .            # or: pip install -e .
polyconvert --help
```

Python ≥ 3.10, standard library only. Optional: `python3-tk` for the
desktop GUI; Node.js enables `node --check` validation of JS output.

## CLI

```sh
polyconvert languages                     # list registered languages
polyconvert detect app.php                # auto-detect a file
polyconvert convert app.py -t java        # convert to stdout
polyconvert convert app.py -t php -o app.php --report report.json
polyconvert convert - -t python --from javascript < snippet.js
polyconvert matrix                        # full NxN self-check
polyconvert gui                           # desktop GUI (needs tkinter)
```

Exit codes: `0` success, `1` conversion/detection failure, `2` usage.
`--json` prints the full machine-readable report (diagnostics, score,
stdlib/type mappings, adapter notes).

## Desktop GUI

```sh
polyconvert gui        # or: python -m polyconvert.gui
```

Side-by-side editor and output, language pickers with auto-detection,
debounced auto-convert (Ctrl+Enter / F5), Open/Save dialogs, score bar
and a diagnostics list with line numbers. Falls back to a clear install
hint when tkinter is unavailable.

## Architecture

```
source ─ lexer ─ parser ─ generic AST ─ lowering ─ PolyIR
PolyIR ─ canonicalise stdlib ─ fold constants ─ semantics ─ generator
       └────────── re-parse validation (fail ⇒ E4001) ── report/score
```

* **Diagnostics** — errors (`E…`), warnings (`W…`) and unsupported
  constructs (`U…`) with source spans; nothing is ever dropped silently.
* **Scoring** — 100 − 8×unsupported − 2×warnings, clamped to 0–100;
  errors force 0.
* **Validation** — every generated output is re-lexed and re-parsed with
  the target adapter before it is accepted.
* **Adapters** — `polyconvert/languages/<id>/{lexer,parser,generator}.py`
  plus mapping tables; see `docs/ROADMAP.md` for the build plan and
  `adapter.notes()` for per-language honesty notes.

## Development

```sh
python -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/pytest            # 53 tests, ~3 s
.venv/bin/python -m polyconvert matrix
```

Layout: `polyconvert/core/` (pipeline), `polyconvert/languages/`
(adapters), `examples/` (samples), `tests/` (pytest suite),
`docs/ROADMAP.md` (engineering plan).

## Honesty rules

* Only claim pairs that are covered by tests.
* Unsupported constructs are reported, never silently dropped.
* Semantics preserved where possible; limitations are documented in
  `adapter.notes()` and in the conversion report.

MIT licensed.
