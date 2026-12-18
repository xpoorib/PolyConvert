"""PolyConvert CLI: convert, detect, languages, matrix."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

EXIT_OK = 0
EXIT_ERRORS = 1
EXIT_USAGE = 2


def _load(path: str) -> tuple[str, str]:
    """Read input text; '-' or empty path means stdin. Returns (text, name)."""
    if path in ("-", ""):
        return sys.stdin.read(), "<stdin>"
    p = Path(path)
    if not p.exists():
        raise SystemExit(f"polyconvert: input file not found: {path}")
    return p.read_text(encoding="utf-8"), p.name


def _write_output(path: Optional[str], text: str) -> None:
    if path in (None, "-", ""):
        sys.stdout.write(text)
        if text and not text.endswith("\n"):
            sys.stdout.write("\n")
        return
    Path(path).write_text(text, encoding="utf-8")


def cmd_convert(args: argparse.Namespace) -> int:
    import polyconvert.languages  # noqa: F401  registers adapters
    from polyconvert.core.converter import (
        ConversionOptions, ConversionError, convert_text,
    )

    text, name = _load(args.input)
    options = ConversionOptions(source=args.source, filename=args.filename or name)
    try:
        result = convert_text(text, args.target, options)
    except ConversionError as exc:
        print(f"polyconvert: {exc}", file=sys.stderr)
        return EXIT_ERRORS
    except Exception as exc:  # noqa: BLE001 — surface unexpected failures
        print(f"polyconvert: internal error: {exc}", file=sys.stderr)
        return EXIT_ERRORS

    diags = result.diagnostics
    if not args.quiet:
        for d in diags.errors:
            loc = (f"{d.span.start.line}:{d.span.start.col}"
                   if d.span else "")
            print(f"error: {d.code}: {d.message}" + (f" ({loc})" if loc else ""),
                  file=sys.stderr)
        for d in diags.warnings:
            if args.verbose:
                print(f"warning: {d.code}: {d.message}", file=sys.stderr)
        for d in diags.unsupported_items:
            if args.verbose:
                print(f"unsupported: {d.code}: {d.message}", file=sys.stderr)

    if args.json:
        print(json.dumps(result.report, indent=2, default=str))
    elif args.report:
        Path(args.report).write_text(
            json.dumps(result.report, indent=2, default=str), encoding="utf-8")

    if args.output is not None or not args.json:
        _write_output(args.output, result.output)

    if not args.quiet and args.output not in (None,) and args.output != "-":
        status = "ok" if result.success else "failed"
        print(f"polyconvert: {result.source_lang} -> {result.target_lang} "
              f"[{status}] score={result.score} "
              f"errors={len(diags.errors)} warnings={len(diags.warnings)} "
              f"unsupported={len(diags.unsupported_items)} "
              f"({result.elapsed_ms} ms)", file=sys.stderr)

    return EXIT_OK if result.success else EXIT_ERRORS


def cmd_languages(_args: argparse.Namespace) -> int:
    import polyconvert.languages  # noqa: F401
    from polyconvert.core.registry import registry

    for adapter in sorted(registry.all(), key=lambda a: a.id):
        exts = ", ".join(adapter.extensions)
        aliases = ", ".join(adapter.aliases)
        print(f"{adapter.id:12} {adapter.name:14} {exts:24}"
              f" aliases: {aliases}")
    return EXIT_OK


def cmd_detect(args: argparse.Namespace) -> int:
    from polyconvert.core.converter import detect_language

    text, name = _load(args.input)
    adapter = detect_language(text, args.filename or name)
    if adapter is None:
        print("unknown", file=sys.stderr)
        return EXIT_ERRORS
    print(adapter.id)
    return EXIT_OK


def cmd_matrix(args: argparse.Namespace) -> int:
    """Run every source language against every target (self-check)."""
    import polyconvert.languages  # noqa: F401
    from polyconvert.core.converter import ConversionOptions, convert_text
    from polyconvert.core.registry import registry

    ids = registry.ids()
    sources: dict[str, str] = {}
    sample_dir = Path(args.samples)
    for sid in ids:
        ad = registry.get(sid)
        for ext in ad.extensions:
            p = sample_dir / f"sample{ext}"
            if p.exists():
                sources[sid] = p.read_text(encoding="utf-8")
                break
    if "python" not in sources:
        print("polyconvert: no sample.py found in "
              f"{sample_dir}", file=sys.stderr)
        return EXIT_USAGE
    for sid in ids:
        if sid in sources:
            continue
        r = convert_text(sources["python"], sid,
                         ConversionOptions(source="python",
                                          filename="sample.py"))
        if r.success and r.output.strip():
            sources[sid] = r.output

    fails = 0
    header = f"{'source':12} " + " ".join(f"{t[:3]:>3}" for t in ids)
    print(header)
    for sid in sorted(sources):
        row = []
        for tid in ids:
            r = convert_text(sources[sid], tid,
                             ConversionOptions(
                                 source=sid,
                                 filename=f"s.{registry.get(sid).extensions[0][1:]}"))
            ok = r.success and not r.diagnostics.errors
            row.append(r.score if ok else 0)
            if not ok:
                fails += 1
        print(f"{sid:12} " + " ".join(f"{v:3d}" for v in row))
    print(("ALL PASS 0 errors" if fails == 0
           else f"{fails} FAILING PAIRS"), file=sys.stderr)
    return EXIT_OK if fails == 0 else EXIT_ERRORS


def cmd_version(_args: argparse.Namespace) -> int:
    from polyconvert.version import __version__
    print(f"polyconvert {__version__}")
    return EXIT_OK


def cmd_validate(args: argparse.Namespace) -> int:
    """Re-lex + re-parse a file with its (or a given) language adapter."""
    import polyconvert.languages  # noqa: F401
    from polyconvert.core.converter import detect_language
    from polyconvert.core.diagnostics import DiagnosticBag
    from polyconvert.core.registry import registry

    text, name = _load(args.input)
    if args.lang:
        adapter = registry.get(args.lang)
    else:
        adapter = detect_language(text, args.filename or name)
        if adapter is None:
            print("polyconvert: cannot detect source language; "
                  "pass --lang", file=sys.stderr)
            return EXIT_ERRORS
    bag = DiagnosticBag()
    try:
        toks = adapter.lexer_cls(text, name, bag).run()
        adapter.parser_cls(toks, name, bag).parse_module()
    except Exception as exc:  # noqa: BLE001
        print(f"invalid {adapter.id}: {exc}", file=sys.stderr)
        return EXIT_ERRORS
    if bag.errors:
        for e in bag.errors:
            line = e.span.start.line if e.span else "?"
            print(f"error: {e.code}: {e.message} (line {line})",
                  file=sys.stderr)
        return EXIT_ERRORS
    print(f"ok: {adapter.id} "
          f"({len(bag.warnings)} warnings, "
          f"{len(bag.unsupported_items)} unsupported)")
    return EXIT_OK


def cmd_gui(_args: argparse.Namespace) -> int:
    from polyconvert.gui.app import main as gui_main
    return gui_main()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="polyconvert",
        description="Offline, deterministic source-code conversion "
                    "(no AI, no network).")
    sub = parser.add_subparsers(dest="command")

    c = sub.add_parser("convert", help="convert a file (or stdin) "
                                       "to a target language")
    c.add_argument("input", help="input file, or '-' for stdin")
    c.add_argument("-t", "--target", required=True,
                   help="target language id (see 'polyconvert languages')")
    c.add_argument("-o", "--output", default=None,
                   help="output file, or '-' for stdout (default)")
    c.add_argument("--source", "--from", dest="source", default=None,
                   help="source language id (default: auto-detect; "
                        "also accepted as --from)")
    c.add_argument("--filename", default=None,
                   help="original filename for detection and diagnostics")
    c.add_argument("--json", action="store_true",
                   help="print the full JSON report to stdout instead "
                        "of the converted code")
    c.add_argument("--report", default=None, metavar="FILE",
                   help="write the JSON report to FILE")
    c.add_argument("-v", "--verbose", action="store_true",
                   help="show warnings and unsupported constructs")
    c.add_argument("-q", "--quiet", action="store_true",
                   help="suppress diagnostics")
    c.set_defaults(func=cmd_convert)

    l = sub.add_parser("languages", help="list registered languages")
    l.set_defaults(func=cmd_languages)

    d = sub.add_parser("detect", help="detect the language of a file")
    d.add_argument("input", help="input file, or '-' for stdin")
    d.add_argument("--filename", default=None)
    d.set_defaults(func=cmd_detect)

    v = sub.add_parser("version", help="print the version")
    v.set_defaults(func=cmd_version)

    val = sub.add_parser("validate", help="re-parse a file with its "
                                          "language adapter")
    val.add_argument("input", help="input file, or '-' for stdin")
    val.add_argument("--lang", default=None,
                     help="language id (default: auto-detect)")
    val.add_argument("--filename", default=None)
    val.set_defaults(func=cmd_validate)

    g = sub.add_parser("gui", help="launch the desktop GUI (requires "
                                   "tkinter)")
    g.set_defaults(func=cmd_gui)

    m = sub.add_parser("matrix", help="run the full conversion matrix "
                                      "against sample files")
    m.add_argument("--samples", default="examples",
                   help="directory containing sample.* files "
                        "(default: examples)")
    m.set_defaults(func=cmd_matrix)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return EXIT_USAGE
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
