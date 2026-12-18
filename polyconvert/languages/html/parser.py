"""HTML parser: reassembles the document into a raw markup statement."""

from __future__ import annotations

from typing import List

from polyconvert.core import ast_nodes as A
from polyconvert.core.parser import ParserBase
from polyconvert.core.tokens import TokenKind


class HTMLParser(ParserBase):
    """HTML is a document format: the parsed output is the source text itself,
    carried as a raw markup statement for downstream generators."""

    def parse_module(self) -> A.Module:
        chunks: List[str] = []
        while not self.at_eof:
            tok = self.current
            if tok.kind in (TokenKind.NEWLINE,):
                chunks.append(self.next().value)
                continue
            if tok.kind is TokenKind.EOF:
                break
            chunks.append(self.next().value)
        text = "".join(chunks)
        if not text.strip():
            return A.Module([])
        return A.Module([A.StrStmt(text, raw=True, span=self.current.span)])
