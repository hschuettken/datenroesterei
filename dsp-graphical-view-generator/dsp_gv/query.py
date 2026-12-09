"""Query generator: IR -> ``definitions.<View>.query`` (CSN query, pattern from spec 5.3).

The generated query is valid but not byte-identical to the DSP write-back (DSP rewrites it on
import from the uiModel, spec 5.1). Projections/filters/calculations are folded into one SELECT;
joins/unions/aggregations are wrapped in sub-SELECTs as needed.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Optional

from . import expr as X
from . import ir
from .ir import Node, View


class QueryError(ValueError):
    pass


@dataclass
class Rel:
    from_item: dict
    cols: list                      # parallel to Node.columns: expression (CSN term) or None
    names: list                     # visible column names (new_name)
    where: list = field(default_factory=list)
    group: list = field(default_factory=list)
    having: list = field(default_factory=list)
    aggregated: bool = False
    simple: bool = False
    alias: str = ""


def _as(term: dict, name: str) -> dict:
    t = dict(term)
    t["as"] = name
    return t


def _is_ref_named(t: dict, name: str) -> bool:
    return set(t) == {"ref"} and t["ref"][-1] == name


def _select(rel: Rel) -> dict:
    cols = []
    for expr, name in zip(rel.cols, rel.names):
        if expr is None:
            continue
        cols.append(expr if _is_ref_named(expr, name) else _as(expr, name))
    sel: dict = {"from": rel.from_item, "columns": cols}
    if rel.where:
        sel["where"] = rel.where
    if rel.group:
        sel["groupBy"] = rel.group
    if rel.having:
        sel["having"] = rel.having
    return {"SELECT": sel}


def _wrap(rel: Rel, alias: str) -> Rel:
    """Wraps the relation as a sub-SELECT with alias."""
    if rel.simple:
        return rel
    sub = _select(rel)
    sub["as"] = alias
    cols = [({"ref": [alias, n]} if e is not None else None) for e, n in zip(rel.cols, rel.names)]
    return Rel(from_item=sub, cols=cols, names=list(rel.names), simple=True, alias=alias)


def _sources(view: View, node: Node) -> dict:
    """Column jc of the node -> [(input index, column index)]."""
    by = {n.name: n for n in view.nodes}
    out: dict[int, list] = {}
    for k, inp in enumerate(node.inputs):
        for j, c in enumerate(by[inp].columns):
            if c.succ is not None and not c.removed:
                out.setdefault(c.succ, []).append((k, j))
    return out


def _resolver(rel: Rel, extra: Optional[dict] = None):
    idx: dict[str, dict] = {}
    for e, n in zip(rel.cols, rel.names):
        if e is not None and n not in idx:
            idx[n] = e
    if extra:
        idx.update(extra)

    def res(name: str) -> dict:
        if name in idx:
            return copy.deepcopy(idx[name])
        raise QueryError(f"Column {name!r} unknown in expression (available: {sorted(idx)[:15]})")
    return res


def build_query(view: View) -> dict:
    by = {n.name: n for n in view.nodes}
    rels: dict[str, Rel] = {}
    used_entities: dict[str, int] = {}

    def rel(n: Node) -> Rel:
        if n.name in rels:
            return rels[n.name]
        ins = [rel(by[i]) for i in n.inputs]
        r = _make(n, ins)
        rels[n.name] = r
        return r

    def _make(n: Node, ins: list) -> Rel:
        if n.kind == ir.ENTITY:
            real = n.orig_name or n.name
            alias = n.src.props.get("alias")
            used_entities[real] = used_entities.get(real, 0) + 1
            frm: dict = {"ref": [real]}
            if alias:
                frm["as"] = alias
            elif used_entities[real] > 1:
                frm["as"] = n.name
            q = alias or (n.name if used_entities[real] > 1 else real)
            return Rel(from_item=frm, cols=[{"ref": [q, c.name]} for c in n.columns], names=[c.new_name for c in n.columns], simple=True, alias=q)
        if n.kind == ir.OUTPUT:
            return _output(n, ins[0])
        src = _sources(view, n)
        if n.kind in (ir.PROJECTION, ir.FILTER, ir.CALC, ir.AGGREGATION):
            inp = ins[0]
            if n.kind in (ir.FILTER, ir.CALC) and inp.aggregated:
                inp = _wrap(inp, n.inputs[0])
            if n.kind == ir.AGGREGATION and inp.aggregated:
                inp = _wrap(inp, n.inputs[0])
            cols = []
            for jc, c in enumerate(n.columns):
                s = src.get(jc)
                cols.append(copy.deepcopy(inp.cols[s[0][1]]) if s and not c.removed else None)
            r = Rel(from_item=inp.from_item, cols=cols, names=[c.new_name for c in n.columns], where=list(inp.where), group=list(inp.group),
                    having=list(inp.having), aggregated=inp.aggregated, simple=False, alias=inp.alias)
            if n.kind == ir.FILTER and n.condition.strip():
                w = X.parse(n.condition, _resolver(r))
                if r.where:
                    r.where = r.where + ["and"] + ([{"xpr": w}] if "or" in w else w)
                else:
                    r.where = w
            elif n.kind == ir.CALC:
                extra: dict = {}
                pending = [jc for jc, c in enumerate(n.columns) if cols[jc] is None and c.expression]
                while pending:                      # columns may reference each other ($projection); order does not matter
                    left, err = [], None
                    for jc in pending:
                        try:
                            t = X.term(n.columns[jc].expression, _resolver(r, extra))
                        except QueryError as e:
                            left.append(jc)
                            err = e
                            continue
                        r.cols[jc] = t
                        extra[n.columns[jc].new_name] = t
                    if len(left) == len(pending):
                        raise err
                    pending = left
            elif n.kind == ir.AGGREGATION:
                resolved = {}
                for jc, c in enumerate(n.columns):
                    e = r.cols[jc]
                    if e is None:
                        continue
                    if c.aggregated:
                        e = {"func": (c.aggregation or "SUM").upper(), "args": [e]}
                        r.cols[jc] = e
                    else:
                        r.group.append(copy.deepcopy(e))
                    resolved[c.new_name] = e
                r.aggregated = True
                if n.condition.strip():
                    r.having = X.parse(n.condition, lambda nm: copy.deepcopy(resolved[nm]) if nm in resolved else (_ for _ in ()).throw(QueryError(f"HAVING: column {nm!r} unknown")))
            return r
        if n.kind == ir.JOIN:
            lrel, rrel = ins
            lrel = _wrap(lrel, n.inputs[0])
            rrel = _wrap(rrel, n.inputs[1])
            on: list = []
            for li, ri in n.mappings:
                if li is None or ri is None:
                    continue
                if on:
                    on.append("and")
                on += [copy.deepcopy(lrel.cols[li]), "=", copy.deepcopy(rrel.cols[ri])]
            j: dict = {"join": n.join_type or "inner", "args": [lrel.from_item, rrel.from_item]}
            if on:
                j["on"] = on
            if n.left_cardinality == "*" and n.right_cardinality == "1":
                j["cardinality"] = {"min": 1, "max": 1}
            cols = []
            for jc in range(len(n.columns)):
                s = src.get(jc)
                if not s:
                    cols.append(None)
                    continue
                k, ji = s[0]
                cols.append(copy.deepcopy((lrel, rrel)[k].cols[ji]))
            return Rel(from_item=j, cols=cols, names=[c.new_name for c in n.columns])
        if n.kind == ir.UNION:
            branches = []
            for k, inp in enumerate(ins):
                inp = _wrap(inp, n.inputs[k]) if inp.aggregated else inp
                cols, names = [], [c.new_name for c in n.columns]
                for jc, c in enumerate(n.columns):
                    hit = [j for kk, j in src.get(jc, []) if kk == k]
                    cols.append(copy.deepcopy(inp.cols[hit[0]]) if hit else {"val": None})
                b = Rel(from_item=inp.from_item, cols=cols, names=names, where=list(inp.where), group=list(inp.group), having=list(inp.having))
                branches.append(_select(b))
            alias = n.name
            frm = {"SET": {"op": "union", "all": bool(n.union_all), "args": branches}, "as": alias}
            return Rel(from_item=frm, cols=[{"ref": [alias, c.new_name]} for c in n.columns], names=[c.new_name for c in n.columns], simple=True, alias=alias)
        raise QueryError(f"Node kind {n.kind} not supported")

    def _output(n, inp: Rel) -> Rel:
        src = _sources(view, n)
        cols = []
        for jc, c in enumerate(n.columns):
            s = src.get(jc)
            cols.append(copy.deepcopy(inp.cols[s[0][1]]) if s else None)
        sel_cols = []
        for jc, c in enumerate(n.columns):
            e = cols[jc]
            if e is None:
                continue
            e = dict(e)
            if not _is_ref_named(e, c.new_name):
                e["as"] = c.new_name
            if c.key:
                e["key"] = True
            sel_cols.append(e)
        for a in view.associations:
            sel_cols.append({"ref": [a.name]})
        sel: dict = {"from": inp.from_item, "columns": sel_cols}
        if inp.where:
            sel["where"] = inp.where
        if inp.group:
            sel["groupBy"] = inp.group
        if inp.having:
            sel["having"] = inp.having
        mix = {}
        for a in view.associations:
            on: list = []
            tcols = _tcols(view, a)
            for s_, t_ in a.mappings:
                if s_ is None or t_ is None:
                    continue
                if on:
                    on.append("and")
                on += [{"ref": ["$projection", n.columns[s_].new_name]}, "=", {"ref": [a.name, tcols[t_].new_name]}]
            mix[a.name] = {"type": "cds.Association", "@EndUserText.label": a.label, "on": on, "target": a.target}
        if mix:
            sel["mixin"] = mix
        r = Rel(from_item=inp.from_item, cols=cols, names=[c.new_name for c in n.columns])
        r.final = {"SELECT": sel}      # type: ignore[attr-defined]
        return r

    out = view.output
    r = rel(out)
    return r.final  # type: ignore[attr-defined]


def _tcols(view: View, a) -> list:
    if a.target_kind == "dim":
        return view.dim_node(a.target).columns
    if a.target_kind == "dac":
        return [d for d in view.dacs if d.name == a.target][0].columns
    return view.node(a.target).columns
