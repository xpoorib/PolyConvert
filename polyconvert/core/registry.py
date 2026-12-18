"""Language registry and the :class:`LanguageAdapter` contract.

Adding a language = writing one adapter package and registering it.  The
conversion pipeline (detect → lex → parse → lower → analyse → transform →
generate → validate → report) is identical for every language.
"""

from __future__ import annotations

import abc
from typing import Dict, List, Optional, Type

from polyconvert.core.diagnostics import DiagnosticBag
from polyconvert.core.tokens import Token


class LanguageAdapter(abc.ABC):
    """Contract every language plugin must fulfil."""

    id: str = ""
    name: str = ""
    extensions: tuple = ()
    aliases: tuple = ()
    keywords: frozenset = frozenset()
    # (regex, weight) content markers used by the detector
    detect_markers: tuple = ()
    # source type syntax -> canonical type name (used by annotation normalisation)
    type_aliases: dict = {}
    # True when the language's parser accepts its own generator output for the
    # supported subset (enables validation-by-reparse).
    reparse_validates: bool = True

    lexer_cls: Optional[type] = None
    parser_cls: Optional[type] = None
    generator_cls: Optional[type] = None

    # ------------------------------------------------------------------ lex
    def tokenize(self, text: str, filename: Optional[str] = None,
                 diagnostics: Optional[DiagnosticBag] = None) -> List[Token]:
        diags = diagnostics if diagnostics is not None else DiagnosticBag()
        assert self.lexer_cls is not None, f"{self.id}: lexer_cls not set"
        return self.lexer_cls(text, filename, diags).run()

    # ---------------------------------------------------------------- parse
    def parse(self, text: str, filename: Optional[str] = None,
              diagnostics: Optional[DiagnosticBag] = None):
        """Return a generic AST :class:`~polyconvert.core.ast_nodes.Module`."""
        from polyconvert.core.parser import ParseAbort
        from polyconvert.core import ast_nodes as A

        diags = diagnostics if diagnostics is not None else DiagnosticBag()
        try:
            tokens = self.tokenize(text, filename, diags)
            assert self.parser_cls is not None, f"{self.id}: parser_cls not set"
            parser = self.parser_cls(tokens, filename, diags)
            module = parser.parse_module()
        except ParseAbort:
            # Error already recorded; synthesise a partial module.
            module = A.Module(body=[], file=filename, source_lang=self.id)
        if module.source_lang == "":
            module.source_lang = self.id
        if module.file is None:
            module.file = filename
        return module

    # ---------------------------------------------------------------- lower
    def lower(self, module, diagnostics: DiagnosticBag, filename: Optional[str] = None):
        from polyconvert.core.lowering import lower
        return lower(module, diagnostics, source_lang=self.id, filename=filename)

    # ------------------------------------------------------------- generate
    def generate(self, ir_module, diagnostics: DiagnosticBag) -> str:
        assert self.generator_cls is not None, f"{self.id}: generator_cls not set"
        return self.generator_cls(diagnostics).generate(ir_module)

    # ------------------------------------------------------------- validate
    def validate_output(self, text: str) -> tuple:
        """Re-lex/re-parse generated output.

        Returns ``(ok, DiagnosticBag)``.  Languages whose parsers accept their
        own generator output get a real syntax check; the structural check
        (IR vs output) happens separately in the converter.
        """
        from polyconvert.core.diagnostics import DiagnosticBag as Bag
        diags = Bag()
        if not self.reparse_validates:
            return True, diags
        try:
            tokens = self.tokenize(text, None, diags)
            if self.parser_cls is None:
                return True, diags
            parser = self.parser_cls(tokens, None, diags)
            parser.parse_module()
        except Exception as exc:  # pragma: no cover - defensive
            diags.error("E4002", f"validation re-parse crashed: {exc}")
        return (not diags.has_errors), diags

    # ------------------------------------------------------------ detection
    def detect_score(self, text: str, filename: Optional[str] = None) -> float:
        """0..1 confidence that ``text`` is written in this language."""
        import re
        score = 0.0
        if filename:
            import os
            ext = os.path.splitext(filename)[1].lower()
            if ext in self.extensions:
                score += 2.0
        for pattern, weight in self.detect_markers:
            try:
                if re.search(pattern, text, re.MULTILINE | re.IGNORECASE):
                    score += weight
            except re.error:  # pragma: no cover - marker typo guard
                pass
        return score

    # --------------------------------------------------------- mapping data
    def type_map(self) -> Dict[str, str]:
        """canonical type -> target type name."""
        return {}

    def stdlib_map(self) -> Dict[str, str]:
        """canonical builtin id -> target template with ``{0}``, ``{1}``..."""
        return {}

    def notes(self) -> List[str]:
        """Honest, human-readable notes about this adapter for the report."""
        return []

    def __repr__(self) -> str:  # pragma: no cover
        return f"<LanguageAdapter {self.id}>"


class LanguageRegistry:
    def __init__(self):
        self._by_id: Dict[str, LanguageAdapter] = {}

    def register(self, adapter: LanguageAdapter) -> LanguageAdapter:
        if not adapter.id:
            raise ValueError("adapter.id must be set")
        self._by_id[adapter.id] = adapter
        return adapter

    def get(self, lang_id: str) -> LanguageAdapter:
        lang_id = (lang_id or "").lower().strip()
        if lang_id in self._by_id:
            return self._by_id[lang_id]
        for adapter in self._by_id.values():
            if lang_id in adapter.aliases or lang_id == adapter.name.lower():
                return adapter
        known = ", ".join(sorted(self._by_id))
        raise KeyError(f"unknown language '{lang_id}' (known: {known})")

    def find(self, lang_id: str) -> Optional[LanguageAdapter]:
        try:
            return self.get(lang_id)
        except KeyError:
            return None

    def all(self) -> List[LanguageAdapter]:
        return sorted(self._by_id.values(), key=lambda a: a.id)

    def by_extension(self, ext: str) -> Optional[LanguageAdapter]:
        ext = ext.lower()
        for adapter in self._by_id.values():
            if ext in adapter.extensions:
                return adapter
        return None

    def ids(self) -> List[str]:
        return [a.id for a in self.all()]

    def __contains__(self, lang_id: str) -> bool:
        return self.find(lang_id) is not None


registry = LanguageRegistry()


def get_adapter(lang_id: str) -> LanguageAdapter:
    return registry.get(lang_id)


def register_language(adapter: LanguageAdapter) -> LanguageAdapter:
    return registry.register(adapter)
