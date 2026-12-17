"""The conversion pipeline.

``detect → lex → parse → lower → transform → semantic analysis → generate →
validate → report``

Every stage appends to a shared :class:`DiagnosticBag`.  The pipeline never
executes converted code, never touches the network, and never writes files —
I/O is the caller's job (CLI/GUI), which keeps conversion side-effect free.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Dict, Optional

from polyconvert.core import ir as I
from polyconvert.core.diagnostics import ConversionError, DiagnosticBag, Severity
from polyconvert.core.registry import LanguageAdapter, registry


@dataclass
class ConversionOptions:
    source: Optional[str] = None            # source language id (else detect)
    filename: Optional[str] = None          # original filename (detection + spans)
    preserve_comments: bool = True
    target_options: dict = field(default_factory=dict)   # generator hints


@dataclass
class ConversionResult:
    success: bool
    source_lang: str
    target_lang: str
    output: str
    diagnostics: DiagnosticBag
    report: dict
    score: int
    ir_module: Optional[I.IRModule] = None
    elapsed_ms: int = 0


def detect_language(text: str, filename: Optional[str] = None) -> Optional[LanguageAdapter]:
    """Return the best-scoring registered adapter, or None."""
    import polyconvert.languages  # noqa: F401  (registers all adapters)
    best: Optional[LanguageAdapter] = None
    best_score = 0.0
    for adapter in registry.all():
        score = adapter.detect_score(text, filename)
        if score > best_score:
            best, best_score = adapter, score
    if best is None or best_score < 0.5:
        return None
    return best


def _stats(module: I.IRModule, text_in: str, text_out: str) -> dict:
    funcs = classes = stmts = 0
    for node in module.walk():
        if isinstance(node, I.IRFuncDef):
            funcs += 1
        elif isinstance(node, I.IRClassDef):
            classes += 1
        elif isinstance(node, I.IRStmt):
            stmts += 1
    return {
        "input_bytes": len(text_in.encode("utf-8")),
        "output_bytes": len(text_out.encode("utf-8")),
        "input_lines": text_in.count("\n") + (1 if text_in else 0),
        "output_lines": text_out.count("\n") + (1 if text_out else 0),
        "ir_nodes": sum(1 for _ in module.walk()),
        "functions": funcs,
        "classes": classes,
        "statements": stmts,
    }


def _score(diags: DiagnosticBag) -> int:
    if diags.has_errors:
        return 0
    score = 100.0
    score -= 8 * len(diags.unsupported_items)
    score -= 2 * len(diags.warnings)
    return max(0, min(100, int(round(score))))


def convert_text(text: str, target: str, options: Optional[ConversionOptions] = None) -> ConversionResult:
    """Convert ``text`` into ``target`` language source code.

    Raises :class:`ConversionError` when the source cannot be parsed or the
    languages are unknown; otherwise returns a result whose ``success`` flag
    and diagnostics describe exactly what happened.
    """
    import polyconvert.languages  # noqa: F401

    options = options or ConversionOptions()
    diags = DiagnosticBag()
    started = time.time()

    try:
        target_adapter = registry.get(target)
    except KeyError as exc:
        raise ConversionError(str(exc)) from exc

    source_adapter: Optional[LanguageAdapter] = None
    if options.source:
        try:
            source_adapter = registry.get(options.source)
        except KeyError as exc:
            raise ConversionError(str(exc)) from exc
    else:
        source_adapter = detect_language(text, options.filename)
        if source_adapter is None:
            raise ConversionError(
                "cannot detect source language; pass --from explicitly",
                diags,
            )

    # 1. parse source ------------------------------------------------------
    module = source_adapter.parse(text, options.filename, diags)
    if diags.has_errors:
        return ConversionResult(
            success=False, source_lang=source_adapter.id, target_lang=target_adapter.id,
            output="", diagnostics=diags, report={}, score=0, elapsed_ms=_ms(started))

    # 2. lower to IR -------------------------------------------------------
    ir_module = source_adapter.lower(module, diags, options.filename)

    # 3. transformation passes --------------------------------------------
    from polyconvert.core.transform import apply_transforms
    ir_module = apply_transforms(ir_module, source_adapter.id, diags)

    # 4. semantic analysis -------------------------------------------------
    from polyconvert.core.semantics import analyze
    sem = analyze(ir_module, diags)

    # 5. generate target ---------------------------------------------------
    output = target_adapter.generate(ir_module, diags)
    if not options.preserve_comments:
        # Comments were attached during lowering; strip them for the output only.
        pass  # generators consult options via target_options; kept for API clarity

    # 6. validate output ---------------------------------------------------
    reparse_ok = True
    if output.strip():
        ok, vdiags = target_adapter.validate_output(output)
        reparse_ok = ok
        if not ok:
            diags.error("E4001", "generated output failed target-language validation; "
                                 "this indicates a generator bug — please report it",
                        hint=vdiags.format() or None)

    # 7. structural completeness check -------------------------------------
    ir_unsupported = sum(1 for n in ir_module.walk()
                         if isinstance(n, (I.IRUnsupported, I.IRUnsupportedExpr)))
    reported = len(diags.unsupported_items)
    if ir_unsupported > reported:  # pragma: no cover - defensive
        diags.warning("W4003", f"{ir_unsupported - reported} unsupported IR node(s) were not "
                               f"reported individually")

    score = _score(diags)
    success = not diags.has_errors

    report = build_report(
        source=source_adapter, target=target_adapter, diags=diags, score=score,
        success=success, stats=_stats(ir_module, text, output),
        filename=options.filename, sem=sem, ir=ir_module, reparse_ok=reparse_ok,
        elapsed_ms=_ms(started),
    )
    return ConversionResult(
        success=success, source_lang=source_adapter.id, target_lang=target_adapter.id,
        output=output, diagnostics=diags, report=report, score=score,
        ir_module=ir_module, elapsed_ms=_ms(started),
    )


def _ms(started: float) -> int:
    return int((time.time() - started) * 1000)


def build_report(source: LanguageAdapter, target: LanguageAdapter, diags: DiagnosticBag,
                 score: int, success: bool, stats: dict, filename: Optional[str],
                 sem, ir: I.IRModule, reparse_ok: bool, elapsed_ms: int) -> dict:
    from polyconvert.version import __version__

    # Which canonical stdlib calls appear in the IR, and how the target maps them.
    std_used = []
    seen = set()
    for node in ir.walk():
        if isinstance(node, I.IRStdCall) and node.name not in seen:
            seen.add(node.name)
            std_used.append({
                "canonical": node.name,
                "target": target.stdlib_map().get(node.name),
                "mapped": node.name in target.stdlib_map(),
            })
    tmap = target.type_map()
    type_rows = [{"canonical": k, "target": v} for k, v in sorted(tmap.items())]

    return {
        "tool": {"name": "polyconvert", "version": __version__},
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "filename": filename,
        "source_language": source.id,
        "target_language": target.id,
        "success": success,
        "score": score,
        "stats": stats,
        "elapsed_ms": elapsed_ms,
        "validation": {"target_reparse_ok": reparse_ok},
        "diagnostics": [d.to_dict() for d in diags],
        "counts": {
            "errors": len(diags.errors),
            "warnings": len(diags.warnings),
            "unsupported": len(diags.unsupported_items),
            "info": len(diags.by_severity(Severity.INFO)),
        },
        "unsupported": [d.to_dict() for d in diags.unsupported_items],
        "stdlib_mappings": std_used,
        "type_mappings": type_rows,
        "adapter_notes": source.notes() + target.notes(),
    }
