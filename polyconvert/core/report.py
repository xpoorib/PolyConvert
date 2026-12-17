"""Conversion report rendering (human-readable text and JSON)."""

from __future__ import annotations

import json
from typing import Optional


def render_text(report: dict, verbose: bool = False) -> str:
    if not report:
        return "no report"
    lines = []
    ok = "OK" if report.get("success") else "FAILED"
    lines.append(f"PolyConvert conversion report — {ok}")
    lines.append(f"  source      : {report.get('source_language')}")
    lines.append(f"  target      : {report.get('target_language')}")
    if report.get("filename"):
        lines.append(f"  file        : {report['filename']}")
    stats = report.get("stats", {})
    lines.append(f"  input       : {stats.get('input_lines')} lines, {stats.get('input_bytes')} bytes")
    lines.append(f"  output      : {stats.get('output_lines')} lines, {stats.get('output_bytes')} bytes")
    lines.append(f"  ir nodes    : {stats.get('ir_nodes')} "
                 f"({stats.get('functions')} functions, {stats.get('classes')} classes, "
                 f"{stats.get('statements')} statements)")
    lines.append(f"  score       : {report.get('score')}/100")
    counts = report.get("counts", {})
    lines.append(f"  diagnostics : {counts.get('errors', 0)} errors, "
                 f"{counts.get('warnings', 0)} warnings, "
                 f"{counts.get('unsupported', 0)} unsupported, "
                 f"{counts.get('info', 0)} notes")
    val = report.get("validation", {})
    lines.append(f"  validation  : target re-parse {'passed' if val.get('target_reparse_ok') else 'FAILED'}")

    unsupported = report.get("unsupported") or []
    if unsupported:
        lines.append("")
        lines.append("Unsupported constructs (never converted silently):")
        for u in unsupported:
            loc = u.get("location", "?")
            lines.append(f"  - [{u.get('code')}] {loc}: {u.get('message')}")

    mapped = [m for m in report.get("stdlib_mappings", []) if m.get("mapped")]
    unmapped = [m for m in report.get("stdlib_mappings", []) if not m.get("mapped")]
    if mapped:
        lines.append("")
        lines.append("Standard-library mappings applied:")
        for m in mapped:
            lines.append(f"  - {m['canonical']}  ->  {m['target']}")
    if unmapped:
        lines.append("")
        lines.append("Canonical builtins with NO target mapping (reported as unsupported):")
        for m in unmapped:
            lines.append(f"  - {m['canonical']}")

    notes = report.get("adapter_notes") or []
    if notes:
        lines.append("")
        lines.append("Adapter notes:")
        for n in notes:
            lines.append(f"  * {n}")

    if verbose:
        diags = report.get("diagnostics") or []
        if diags:
            lines.append("")
            lines.append("All diagnostics:")
            for d in diags:
                loc = d.get("location", "")
                lines.append(f"  {d.get('severity')} [{d.get('code')}] {loc}: {d.get('message')}")
    return "\n".join(lines)


def render_json(report: dict, indent: int = 2) -> str:
    return json.dumps(report, indent=indent, ensure_ascii=False, default=str)


def write_report(report: dict, path: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(render_json(report))
        fh.write("\n")
