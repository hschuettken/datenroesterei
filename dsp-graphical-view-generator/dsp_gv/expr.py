"""SQL expression (HANA subset) -> CSN expression (spec 5.4).

``parse(text, resolve)`` returns a flat token list (for ``where``/``having``);
``term(text, resolve)`` a single term (for column expressions).
``resolve(name) -> dict`` maps an identifier to a CSN term (e.g. ``{"ref": [alias, col]}``).
"""
from __future__ import annotations

import re
from typing import Callable, Optional

KEYWORDS = {"case", "when", "then", "else", "end", "and", "or", "not", "in", "is", "like", "between", "null", "distinct", "as"}
_TOK = re.compile(r"""
    \s*(?:
      (?P<str>'(?:[^']|'')*')
     |(?P<qid>"(?:[^"]|"")*")
     |(?P<param>:[A-Za-z_][A-Za-z0-9_]*)
     |(?P<num>\d+(?:\.\d+)?)
     |(?P<id>[A-Za-z_/][A-Za-z0-9_$#/.]*)
     |(?P<op><>|!=|<=|>=|\|\||[=<>+\-*/%])
     |(?P<lp>\()|(?P<rp>\))|(?P<comma>,)
    )""", re.X)


class ExprError(ValueError):
    pass


def tokenize(text: str) -> list[tuple[str, str]]:
    pos, out = 0, []
    text = text.strip()
    while pos < len(text):
        m = _TOK.match(text, pos)
        if not m or m.end() == pos:
            raise ExprError(f"Unexpected character at position {pos}: {text[pos:pos+20]!r} in {text!r}")
        pos = m.end()
        kind = m.lastgroup
        out.append((kind, m.group(kind)))
    return out


def _num(s: str):
    return float(s) if "." in s else int(s)


class _P:
    def __init__(self, toks, resolve: Callable[[str], dict]):
        self.t, self.i, self.res = toks, 0, resolve

    def peek(self, k=0):
        return self.t[self.i + k] if self.i + k < len(self.t) else (None, None)

    def take(self):
        x = self.t[self.i]
        self.i += 1
        return x

    # list of tokens up to the closing ")" or end
    def seq(self, stop_comma=False) -> list:
        out: list = []
        while self.i < len(self.t):
            k, v = self.peek()
            if k == "rp" or (stop_comma and k == "comma"):
                break
            out.extend(self.item(out))
        return out

    def item(self, prev: list) -> list:
        k, v = self.take()
        if k == "str":
            return [{"val": v[1:-1].replace("''", "'")}]
        if k == "num":
            return [{"val": _num(v)}]
        if k == "param":
            return [{"ref": [v[1:]], "param": True}]
        if k == "qid":
            return [self.res(v[1:-1].replace('""', '"'))]
        if k == "op":
            if v == "-" and self.peek()[0] == "num" and (not prev or isinstance(prev[-1], str)):
                return [{"val": -_num(self.take()[1])}]
            return [v]
        if k == "lp":
            # IN list?
            if prev and prev[-1] == "in":
                items = [self.group(self.seq(stop_comma=True))]
                while self.peek()[0] == "comma":
                    self.take()
                    items.append(self.group(self.seq(stop_comma=True)))
                self.expect_rp()
                return [{"list": items}]
            inner = self.seq()
            self.expect_rp()
            return [{"xpr": inner}]
        if k == "id":
            low = v.lower()
            if low == "null":
                # NULL after IS [NOT] stays a keyword, otherwise a literal
                if prev and (prev[-1] == "is" or (prev[-1] == "not" and len(prev) > 1 and prev[-2] == "is")):
                    return ["null"]
                return [{"val": None}]
            if low in ("true", "false"):
                return [{"val": low == "true"}]
            if low in KEYWORDS:
                return [low]
            if self.peek()[0] == "lp":                # function call
                self.take()
                args = []
                if self.peek()[0] != "rp":
                    args.append(self.group(self.seq(stop_comma=True)))
                    while self.peek()[0] == "comma":
                        self.take()
                        args.append(self.group(self.seq(stop_comma=True)))
                self.expect_rp()
                f = {"func": v.upper()}
                if args:
                    f["args"] = args
                return [f]
            if v.upper() in ("CURRENT_DATE", "CURRENT_TIMESTAMP", "CURRENT_TIME", "CURRENT_UTCDATE", "CURRENT_UTCTIMESTAMP"):
                return [{"func": v.upper()}]
            return [self.res(v)]
        raise ExprError(f"Unexpected token {k} {v}")

    def expect_rp(self):
        k, _ = self.take() if self.i < len(self.t) else (None, None)
        if k != "rp":
            raise ExprError("')' expected")

    @staticmethod
    def group(toks: list) -> dict:
        if len(toks) == 1 and isinstance(toks[0], dict):
            return toks[0]
        return {"xpr": toks}


def parse(text: str, resolve: Optional[Callable[[str], dict]] = None) -> list:
    """Flat CSN token list (where/having)."""
    p = _P(tokenize(text), resolve or (lambda n: {"ref": [n]}))
    out = p.seq()
    if p.i != len(p.t):
        raise ExprError(f"Expression not fully parsed: {text!r}")
    return out


def term(text: str, resolve: Optional[Callable[[str], dict]] = None) -> dict:
    """Single term for a column (ref/val/func/xpr)."""
    toks = parse(text, resolve)
    if len(toks) == 1 and isinstance(toks[0], dict):
        return toks[0]
    return {"xpr": toks}


def identifiers(text: str) -> set[str]:
    """All identifiers of an expression that are not keywords, excluding function names and parameters."""
    seen: set[str] = set()

    def res(n):
        seen.add(n)
        return {"ref": [n]}
    parse(text, res)
    return seen
