"""Helpers shared by language adapters (type rendering, canonicalisation)."""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def split_top_level(text: str, sep: str = ",") -> List[str]:
    """Split on ``sep`` respecting nested brackets and quotes."""
    parts: List[str] = []
    depth = 0
    current = []
    quote: Optional[str] = None
    for ch in text:
        if quote:
            current.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "'\"":
            quote = ch
            current.append(ch)
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == sep and depth == 0:
            parts.append("".join(current))
            current = []
            continue
        current.append(ch)
    if current:
        parts.append("".join(current))
    return [p.strip() for p in parts]


def split_base(text: str) -> Tuple[str, Optional[str]]:
    """``list[str]`` → ``("list", "str")``; ``int`` → ``("int", None)``.

    Also understands Java/C# style ``List<String>`` generics.
    """
    text = text.strip()
    if "[" not in text and "<" in text and text.endswith(">"):
        depth = 0
        open_i = -1
        for i, ch in enumerate(text):
            if ch == "<":
                depth += 1
                if depth == 1:
                    open_i = i
            elif ch == ">":
                depth -= 1
                if depth == 0 and i == len(text) - 1 and open_i > 0:
                    return text[:open_i].strip(), text[open_i + 1:i].strip()
                if depth < 0:
                    break
    depth = 0
    for i, ch in enumerate(text):
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth == 0 and i == len(text) - 1 and text[i] == "]":
                inner = text[:i]
                # find matching '[' for this ']'
                d = 0
                for j, c in enumerate(inner):
                    if c == "[":
                        d += 1
                    elif c == "]":
                        d -= 1
                if "[" in inner:
                    k = inner.index("[")
                    return inner[:k].strip(), inner[k + 1:].strip()
        if depth == 0 and ch in "([{":
            k = i
            if text.endswith(("]", ")")):
                return text[:k].strip(), text[k + 1:-1].strip()
            return text[:k].strip(), text[k + 1:-1].strip()
    return text, None


def render_type_text(text: str, mapping: Dict[str, str], style: str = "angle",
                     void: str = "void") -> str:
    """Render a canonical type expression (``list[str]``) for a target language.

    ``mapping`` maps canonical base names to target base names.  Unknown bases
    (user-defined classes) pass through unchanged.
    """
    text = (text or "").strip()
    if not text:
        return void
    base, args = split_base(text)
    key = base.strip().rstrip("?")   # C# nullable 'int?' -> 'int' elsewhere
    tname = mapping.get(key.lower(), key)
    if key.lower() == "void":
        tname = mapping.get("void", void)
    if args is None:
        return tname
    rendered = [render_type_text(a, mapping, style, void) for a in split_top_level(args)]
    if not rendered:
        return tname
    if style == "bracket":
        return f"{tname}[{', '.join(rendered)}]"
    if style == "angle":
        return f"{tname}<{', '.join(rendered)}>"
    if style == "php":
        if tname.lower() in ("array", "list"):
            return f"{rendered[0]}[]" if rendered else "array"
        if tname.lower() in ("dict", "map"):
            return "array"
        if len(rendered) > 1:
            return tname
        return tname
    if style == "none":
        return tname
    return tname


def canonicalize_type(text: str, aliases: Dict[str, str]) -> str:
    """Rewrite source type words to canonical names using word boundaries."""
    if not aliases:
        return text

    def repl(m: re.Match) -> str:
        word = m.group(0)
        if word in aliases:
            return aliases[word]
        low = word.lower()
        for k, v in aliases.items():
            if k.lower() == low:
                return v
        return word

    return _WORD_RE.sub(repl, text)
