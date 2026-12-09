"""Round-trip check: CSN -> IR -> CSN, comparison without UUIDs.

The uiModel object graphs are compared via a Weisfeiler-Lehman hash: each object is described by its
properties, with UUID references (values and map keys) replaced by the hash of the referenced object;
several rounds. Two uiModels count as equal if the multisets of hashes match (order and IDs do not
matter; key order only matters for ``compoundKeySequence``).
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from typing import Any

from . import emitter, parser
from .props import is_uuid

ORDERED = {"compoundKeySequence"}
ROUNDS = 7


def _abs(v: Any, h: dict | None, contents: dict, key: str = "") -> Any:
    if isinstance(v, str):
        if v in contents:
            return ("R", h[v] if h is not None else "")
        return v
    if isinstance(v, dict):
        items = []
        for k, x in v.items():
            kk = ("R", h[k] if h is not None else "") if k in contents else k
            items.append((kk, _abs(x, h, contents)))
        if key in ORDERED:
            return ("O", items)
        return ("D", sorted(items, key=lambda t: json.dumps(t, sort_keys=True, default=str)))
    if isinstance(v, list):
        return [_abs(x, h, contents) for x in v]
    return v


def _digest(o: Any) -> str:
    return hashlib.sha1(json.dumps(o, sort_keys=True, default=str).encode()).hexdigest()[:16]


def wl_hashes(contents: dict, rounds: int = ROUNDS) -> dict[str, str]:
    h: dict[str, str] | None = None
    for _ in range(rounds):
        nh = {}
        for oid, o in contents.items():
            nh[oid] = _digest([(k, _abs(v, h, contents, k)) for k, v in sorted(o.items())])
        h = nh
    return h


def masked(o: dict, contents: dict) -> dict:
    return {k: _abs(v, None, contents, k) for k, v in o.items()}


def reachable(contents: dict) -> dict:
    """Only objects reachable from the model (orphaned objects are DSP leftovers)."""
    root = [i for i, o in contents.items() if o["classDefinition"].endswith("querybuilder.Model")]
    seen, stack = set(), list(root)
    while stack:
        i = stack.pop()
        if i in seen or i not in contents:
            continue
        seen.add(i)
        def walk(v):
            if isinstance(v, str):
                if v in contents:
                    stack.append(v)
            elif isinstance(v, dict):
                for k, x in v.items():
                    if k in contents:
                        stack.append(k)
                    walk(x)
            elif isinstance(v, list):
                for x in v:
                    walk(x)
        walk(contents[i])
    return {i: contents[i] for i in contents if i in seen}


def compare_ui(a: dict, b: dict) -> dict:
    """a, b = uiModel contents. -> {'equal': bool, 'missing': Counter, 'added': Counter, 'props': Counter}"""
    n_all = len(a)
    a, b = reachable(a), reachable(b)
    ha, hb = wl_hashes(a), wl_hashes(b)
    ca = Counter((a[i]["classDefinition"], x) for i, x in ha.items())
    cb = Counter((b[i]["classDefinition"], x) for i, x in hb.items())
    ua, ub = ca - cb, cb - ca
    res = {"equal": not ua and not ub, "objects_a": len(a), "objects_b": len(b), "orphans": n_all - len(a),
           "unmatched": sum(ua.values()) + sum(ub.values()), "props": Counter(), "samples": []}
    if res["equal"]:
        return res
    # differences at property level: pair objects of the same class + name
    ra = [i for i in a if (a[i]["classDefinition"], ha[i]) in ua]
    rb = [i for i in b if (b[i]["classDefinition"], hb[i]) in ub]
    pool: dict[tuple, list] = {}
    for i in rb:
        k = (b[i]["classDefinition"], b[i].get("name"), b[i].get("newName"))
        pool.setdefault(k, []).append(i)
    for i in ra:
        o = a[i]
        k = (o["classDefinition"], o.get("name"), o.get("newName"))
        cls = o["classDefinition"].rsplit(".", 1)[-1]
        if pool.get(k):
            j = pool[k].pop(0)
            ma, mb = masked(o, a), masked(b[j], b)
            for p in set(ma) | set(mb):
                if ma.get(p, "<missing>") != mb.get(p, "<missing>"):
                    kind = "missing" if p not in mb else ("extra" if p not in ma else "different")
                    res["props"][(cls, p, kind)] += 1
                    if len(res["samples"]) < 6:
                        res["samples"].append((cls, o.get("name"), p, ma.get(p), mb.get(p)))
        else:
            res["props"][(cls, "<object>", "missing")] += 1
    for k, lst in pool.items():
        for j in lst:
            res["props"][(k[0].rsplit(".", 1)[-1], "<object>", "extra")] += 1
    return res


def deep_diff(a: Any, b: Any, path: str = "") -> list[str]:
    out: list[str] = []
    if isinstance(a, dict) and isinstance(b, dict):
        for k in set(a) | set(b):
            if k not in a:
                out.append(f"{path}/{k}: extra")
            elif k not in b:
                out.append(f"{path}/{k}: missing")
            else:
                out += deep_diff(a[k], b[k], f"{path}/{k}")
    elif a != b:
        out.append(f"{path}: different")
    return out


def _qcols(q) -> list:
    s = q.get("SELECT") if isinstance(q, dict) else None
    if not s:
        return []
    out = []
    for c in s.get("columns", []):
        out.append(c.get("as") or (c["ref"][-1] if "ref" in c else None))
    return out


def _qshape(q) -> tuple:
    t = json.dumps(q)
    return tuple(x in t for x in ('"join": "inner"', '"join": "left"', '"SET"', '"groupBy"', '"where"', '"mixin"', '"having"'))


def roundtrip_csn(csn: dict, use_extra: bool = True, regen_query: bool = False) -> list[dict]:
    """Returns one result per view."""
    pkg = parser.parse_package(csn)
    results = []
    for v in pkg.views:
        name = v.name
        orig_ui = parser.load_ui(csn["editorSettings"][name])
        if regen_query:
            v.query = None
        cdef, entry = emitter.emit_view(v, use_extra, lenient_query=regen_query)
        new_ui = parser.load_ui(entry)
        r = compare_ui(orig_ui, new_ui)
        odef = {k: x for k, x in csn["definitions"][name].items() if k != "query"}
        ndef = {k: x for k, x in cdef.items() if k != "query"}
        dd = deep_diff(odef, ndef)
        qa = csn["definitions"][name].get("query")
        results.append({"view": name, "ui_equal": r["equal"], "ui": r, "def_equal": not dd, "def_diff": dd,
                        "query_equal": qa == cdef.get("query"), "warnings": list(v.warnings),
                        "query_cols_equal": sorted(map(str, _qcols(qa))) == sorted(map(str, _qcols(cdef.get("query")))) if qa else None,
                        "query_shape_equal": _qshape(qa) == _qshape(cdef.get("query")) if qa else None})
    return results


def extras_of(view) -> "Counter":
    """Which properties exist only in ``extra``/``props`` (untyped)? -> Counter((location, key))"""
    from . import ir
    c: Counter = Counter()
    for n in view.nodes:
        for col in n.columns:
            for k in col.extra:
                c[("Element", k)] += 1
        for k in n.extra:
            c[(ir.CLASS_OF_KIND[n.kind], k)] += 1
        if n.kind == ir.ENTITY:
            for k in n.src.props:
                c[("Entity(props)", k)] += 1
        if n.kind == ir.OUTPUT:
            for k in n.props:
                c[("Output(props)", k)] += 1
    for d in view.dim_nodes:
        for col in d.columns:
            for k in col.extra:
                c[("Element", k)] += 1
        for k in d.src.props:
            c[("DimensionNode(props)", k)] += 1
    for a in view.associations:
        for k in a.extra:
            c[("Association", k)] += 1
    for k in view.model.extra:
        c[("Model", k)] += 1
    for k in view.def_extra:
        c[("Definition", k)] += 1
    for n, ex in view.elem_extra.items():
        for k in ex:
            c[("Definition-Element", k)] += 1
    return c
