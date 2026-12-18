"""CSS parser: validates brace balance and reassembles the stylesheet."""

from __future__ import annotations

from typing import List

from polyconvert.core import ast_nodes as A
from polyconvert.core.parser import ParserBase
from polyconvert.core.tokens import TokenKind


class CSSParser(ParserBase):
    def parse_module(self) -> A.Module:
        chunks: List[str] = []
        depth = 0
        while not self.at_eof:
            tok = self.current
            if tok.kind is TokenKind.EOF:
                break
            if tok.kind is TokenKind.PUNCT and tok.value == "{":
                depth += 1
            elif tok.kind is TokenKind.PUNCT and tok.value == "}":
                depth -= 1
                if depth < 0:
                    self.d.error("E8203", "unmatched '}' in stylesheet", tok.span)
                    depth = 0
            chunks.append(self.next().value)
        if depth > 0:
            self.d.error("E8204", f"unbalanced '{{': {depth} rule(s) not closed",
                         self.current.span)
        text = "".join(chunks)
        if not text.strip():
            return A.Module([])
        return A.Module([A.StrStmt(text, raw=True, span=self.current.span)])
