# Vendored from research/nba_news/nba_news/pdf.py (first-party, stdlib only) so STRYKE has no cross-package import.
"""Minimal stdlib PDF text-run extractor, enough for the NBA's official injury report.

The report is a GemBox-generated table: WinAnsi fonts, one BT/ET block per table cell, words placed with
absolute-then-relative Td. We walk the page tree in order, inflate each page's content stream and return
text runs (page, x, y, text) where one run = one BT block. y grows downward (the page flips its CTM).
Anything fancier (CID fonts, Type3, xref streams for the page tree) is out of scope and raises.
"""
from __future__ import annotations

import re
import zlib
from dataclasses import dataclass

_OBJ = re.compile(rb"(\d+)\s+0\s+obj(.*?)endobj", re.S)
_STREAM = re.compile(rb"stream\r?\n(.*?)\r?\nendstream", re.S)
_REF = re.compile(rb"(\d+)\s+0\s+R")


@dataclass
class Run:
    page: int
    x: float
    y: float
    text: str


def _objects(b: bytes) -> dict[int, bytes]:
    return {int(m.group(1)): m.group(2) for m in _OBJ.finditer(b)}


def _dict_part(o: bytes) -> bytes:
    i = o.find(b"stream")
    return o if i < 0 else o[:i]


def _stream(o: bytes) -> bytes:
    m = _STREAM.search(o)
    if not m:
        return b""
    data = m.group(1)
    if b"FlateDecode" in _dict_part(o):
        try:
            return zlib.decompress(data)
        except zlib.error:
            return zlib.decompressobj().decompress(data)
    return data


def _pages(objs: dict[int, bytes]) -> list[int]:
    root = next((n for n, o in objs.items() if re.search(rb"/Type\s*/Pages\b", _dict_part(o))
                 and not re.search(rb"/Parent\s", _dict_part(o))), None)
    if root is None:
        raise ValueError("no page tree")
    out: list[int] = []

    def walk(n: int, depth: int = 0) -> None:
        d = _dict_part(objs[n])
        if re.search(rb"/Type\s*/Page\b", d):
            out.append(n)
            return
        kids = re.search(rb"/Kids\s*\[(.*?)\]", d, re.S)
        if kids and depth < 20:
            for k in _REF.findall(kids.group(1)):
                walk(int(k), depth + 1)

    walk(root)
    return out


def _contents(objs: dict[int, bytes], page: int) -> bytes:
    d = _dict_part(objs[page])
    m = re.search(rb"/Contents\s*(\[(.*?)\]|(\d+)\s+0\s+R)", d, re.S)
    if not m:
        return b""
    refs = _REF.findall(m.group(2)) if m.group(2) is not None else [m.group(3)]
    return b"\n".join(_stream(objs[int(r)]) for r in refs if int(r) in objs)


_TOK = re.compile(rb"\((?:\\.|[^\\)])*\)|\[(?:\((?:\\.|[^\\)])*\)|[^\]])*\]|<[0-9A-Fa-f\s]*>|/[^\s/\[\]()<>]+|[-+]?\d*\.?\d+|[A-Za-z'\"*]+")
_ESC = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f", b"(": b"(", b")": b")", b"\\": b"\\"}


def _lit(tok: bytes) -> str:
    s = tok[1:-1]
    out = bytearray()
    i = 0
    while i < len(s):
        c = s[i:i + 1]
        if c == b"\\" and i + 1 < len(s):
            n = s[i + 1:i + 2]
            if n in _ESC:
                out += _ESC[n]
                i += 2
                continue
            m = re.match(rb"[0-7]{1,3}", s[i + 1:i + 4])
            if m:
                out.append(int(m.group(0), 8) & 255)
                i += 1 + len(m.group(0))
                continue
            i += 1
            continue
        out += c
        i += 1
    return out.decode("cp1252", "replace")


def _show(tok: bytes) -> str:
    if tok.startswith(b"("):
        return _lit(tok)
    if tok.startswith(b"<"):
        h = re.sub(rb"\s", b"", tok[1:-1])
        return bytes.fromhex(h.decode()).decode("cp1252", "replace")
    if tok.startswith(b"["):
        parts = []
        for t in re.findall(rb"\((?:\\.|[^\\)])*\)|[-+]?\d*\.?\d+", tok[1:-1]):
            if t.startswith(b"("):
                parts.append(_lit(t))
            elif float(t) < -200:      # a big negative kern is a word gap
                parts.append(" ")
        return "".join(parts)
    return ""


def runs(pdf: bytes) -> list[Run]:
    objs = _objects(pdf)
    out: list[Run] = []
    for pno, page in enumerate(_pages(objs), 1):
        content = _contents(objs, page)
        stack: list[bytes] = []
        x = y = lx = ly = 0.0
        words: list[str] = []
        start = None
        lead = 0.0
        for m in _TOK.finditer(content):
            t = m.group(0)
            if t[:1].isalpha() or t in (b"'", b'"'):
                op = t
                if op == b"BT":
                    x = y = lx = ly = 0.0
                    words, start = [], None
                elif op == b"ET":
                    if words and start:
                        out.append(Run(pno, round(start[0], 2), round(start[1], 2), " ".join(w for w in words if w.strip())))
                    words, start = [], None
                elif op in (b"Td", b"TD") and len(stack) >= 2:
                    dx, dy = float(stack[-2]), float(stack[-1])
                    lx, ly = lx + dx, ly + dy
                    x, y = lx, ly
                    if op == b"TD":
                        lead = -dy
                elif op == b"Tm" and len(stack) >= 6:
                    lx, ly = float(stack[-2]), float(stack[-1])
                    x, y = lx, ly
                elif op == b"TL" and stack:
                    lead = float(stack[-1])
                elif op == b"T*":
                    ly -= lead
                    lx, x, y = lx, lx, ly
                elif op in (b"Tj", b"TJ", b"'", b'"') and stack:
                    if op in (b"'", b'"'):
                        ly -= lead
                        x, y = lx, ly
                    if start is None:
                        start = (x, y)
                    words.append(_show(stack[-1]))
                stack = []
            else:
                stack.append(t)
    return out
