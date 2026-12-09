"""Validator: reference integrity, name consistency and known DSP rules (spec ch. 7).

``validate_view(view)`` checks the IR, ``validate_csn(csn)`` additionally checks the raw uiModel references.
Result: list of ``Issue`` (``level`` = error | warning | info). Rules marked ``UNTESTED`` are not
exercised in the test corpus/imports and are reported as warnings.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Optional

from . import expr as X
from . import ir
from .ir import View
from .naming import NamingConfig, check_view
from .props import is_uuid

NUMERIC = {"cds.Decimal", "cds.DecimalFloat", "cds.Integer", "cds.Integer64", "cds.Double", "cds.hana.TINYINT", "cds.hana.SMALLINT"}


@dataclass
class Issue:
    level: str          # error | warning | info
    code: str
    where: str
    message: str

    def __str__(self) -> str:
        return f"{self.level.upper():7} {self.code} {self.where}: {self.message}"


def validate_view(view: View, naming: Optional[NamingConfig] = None, strict_layout: bool = False) -> list[Issue]:
    I: list[Issue] = []

    def add(level, code, where, msg):
        I.append(Issue(level, code, f"{view.name}/{where}" if where else view.name, msg))

    by = {}
    for n in view.nodes:
        if n.name in by:
            add("error", "V001", n.name, "duplicate node name")
        by[n.name] = n
    outs = [n for n in view.nodes if n.kind == ir.OUTPUT]
    if len(outs) != 1:
        add("error", "V001", "", f"{len(outs)} output nodes (exactly one expected)")
        return I
    out = outs[0]
    arity = {ir.ENTITY: (0, 0), ir.PROJECTION: (1, 1), ir.FILTER: (1, 1), ir.CALC: (1, 1), ir.AGGREGATION: (1, 1),
             ir.JOIN: (2, 2), ir.UNION: (2, 99), ir.OUTPUT: (1, 1)}
    succ_count: dict[str, int] = {n.name: 0 for n in view.nodes}
    for n in view.nodes:
        lo, hi = arity[n.kind]
        if not (lo <= len(n.inputs) <= hi):
            add("error", "V001", n.name, f"{len(n.inputs)} inputs (expected {lo}..{hi})")
        for i in n.inputs:
            if i not in by:
                add("error", "V001", n.name, f"unknown input {i!r}")
            else:
                succ_count[i] += 1
    for k, c in succ_count.items():
        n = by[k]
        if n.kind == ir.OUTPUT and c:
            add("error", "V001", k, "output has a successor")
        elif n.kind != ir.OUTPUT and c != 1:
            add("error", "V001", k, f"{c} successors (exactly one expected; forks are not exercised)")
    # cycles / reachability
    seen: set[str] = set()

    def walk(n, stack=()):
        if n.name in stack:
            add("error", "V001", n.name, "cycle in graph")
            return
        seen.add(n.name)
        for i in n.inputs:
            if i in by:
                walk(by[i], stack + (n.name,))
    walk(out)
    for n in view.nodes:
        if n.name not in seen:
            add("error", "V001", n.name, "node not connected to the output")

    # --- column chaining ---
    for n in view.nodes:
        names = [c.new_name for c in n.columns]
        if n.kind in (ir.OUTPUT, ir.ENTITY) and len(set(names)) != len(names):
            dups = sorted({x for x in names if names.count(x) > 1})
            add("error", "V018", n.name, f"duplicate column names {dups}")
        succ = view.successor(n) if n.kind != ir.OUTPUT else None
        for j, c in enumerate(n.columns):
            where = f"{n.name}.{c.new_name}"
            if c.removed:
                if n.kind != ir.PROJECTION:
                    add("error", "V020", where, "isRemoved only allowed in projections")
                if c.succ is not None:
                    add("error", "V002", where, "removed column must not have a successorElement")
            elif succ is not None:
                if c.succ is None:
                    add("error", "V002", where, "successorElement missing")
                elif not (0 <= c.succ < len(succ.columns)):
                    add("error", "V002", where, f"successorElement {c.succ} outside of {succ.name}")
                else:
                    t = succ.columns[c.succ]
                    if n.kind in (ir.PROJECTION, ir.FILTER, ir.CALC, ir.AGGREGATION) and succ.kind not in (ir.JOIN, ir.UNION):
                        if t.name != c.name:
                            add("warning", "V003", where, f"name {c.name!r} -> {t.name!r}: 'name' should stay the original name along the chain")
                        if succ.kind in (ir.FILTER, ir.CALC, ir.AGGREGATION, ir.OUTPUT) and t.new_name != c.new_name:
                            add("error", "V003", where, f"newName {c.new_name!r} -> {t.new_name!r}: only projections may rename")
            elif n.kind == ir.OUTPUT and c.succ is not None:
                add("error", "V002", where, "output column must not have a successorElement")
            for p, ref in c.refs.items():
                if ref not in names:
                    add("error", "V012", where, f"{p} -> {ref!r} not in the same node")
            if n.kind != ir.AGGREGATION and c.aggregated:
                add("error", "V006", where, "isAggregated only in aggregation nodes")
        # source uniqueness (except union)
        if succ is not None and succ.kind not in (ir.UNION,):
            tg = [c.succ for c in n.columns if c.succ is not None]
            if len(tg) != len(set(tg)):
                add("error", "V002", n.name, "several columns point to the same successor element")
        # does every element of the successor get reached? (warning)
        if succ is not None and succ.kind in (ir.PROJECTION, ir.FILTER, ir.OUTPUT, ir.AGGREGATION):
            hit = {c.succ for c in n.columns if c.succ is not None}
            miss = [succ.columns[k].new_name for k in range(len(succ.columns)) if k not in hit]
            if miss and succ.kind != ir.CALC:
                add("warning", "V002", succ.name, f"columns without input element: {miss[:6]}")

    # --- node-type specific ---
    params = {p.name for p in out.parameters}
    for n in view.nodes:
        inp = by.get(n.inputs[0]) if n.inputs else None
        if n.kind == ir.FILTER:
            cols = {c.new_name for c in inp.columns if not c.removed} if inp else set()
            try:
                X.parse(n.condition, lambda x: (_ for _ in ()).throw(KeyError(x)) if x not in cols else {"ref": [x]})
            except KeyError as e:
                add("error", "V004", n.name, f"filter uses column {e.args[0]!r} that the direct predecessor {inp.name!r} does not provide (add a projection before it)")
            except X.ExprError as e:
                add("error", "V004", n.name, f"condition not readable: {e}")
            _check_params(add, n, n.condition, params)
        elif n.kind == ir.CALC:
            cols = {c.new_name for c in inp.columns if not c.removed} if inp else set()
            newc = {c.new_name for c in n.columns}
            for c in n.columns:
                if c.expression is None:
                    add("error", "V005", f"{n.name}.{c.new_name}", "calculated element without expression")
                    continue
                try:
                    ids = X.identifiers(c.expression)
                except X.ExprError as e:
                    add("error", "V005", f"{n.name}.{c.new_name}", f"expression not readable: {e}")
                    continue
                unknown = [i for i in ids if i not in cols and i not in newc]
                if unknown:
                    add("error", "V005", f"{n.name}.{c.new_name}", f"expression uses unknown columns {unknown}")
                _check_params(add, n, c.expression, params)
        elif n.kind == ir.AGGREGATION:
            agg = [c for c in n.columns if c.aggregated]
            if not agg:
                add("error", "V006", n.name, "aggregation needs at least one aggregated column (isAggregated + defaultAggregation, e.g. MAX); DSP rejects pure grouping")
            for c in agg:
                if not c.aggregation:
                    add("error", "V006", f"{n.name}.{c.new_name}", "aggregated column without defaultAggregation")
                elif c.aggregation not in ("SUM", "MAX"):
                    add("warning", "V006", f"{n.name}.{c.new_name}", f"UNTESTED: aggregation function {c.aggregation} was never confirmed in a tenant (SUM and MAX were)")
                if c.aggregation in ("MAX", "MIN") and c.type == "cds.String" and not c.key:
                    add("info", "V006", f"{n.name}.{c.new_name}", "MAX/MIN on string column (confirmed in a live tenant)")
            if n.condition.strip():
                # DSP deploy fails with 'could not be deployed as the CSN compilation resulted in an invalid SQL' (see HAVING note)
                add("error", "V022", n.name, "HAVING (condition on the aggregation node) is rejected by DSP at deploy (invalid SQL). "
                    "Pattern: filter node AFTER the aggregation (spec: 'having:' is converted automatically; CSN: filter node with condition)")
        elif n.kind == ir.JOIN:
            add("info", "V007", n.name, "join node inner/left confirmed in a live tenant (mappings must point at the elements of the input nodes)")
            if n.join_type not in (None, "left"):
                add("warning", "V007", n.name, f"UNTESTED/experimental: join type {n.join_type!r} is not exercised in the corpus (exercised: inner, left)")
            if len(n.inputs) == 2:
                l, r = by.get(n.inputs[0]), by.get(n.inputs[1])
                if l is r:
                    add("error", "V007", n.name, "left and right input are the same node")
                if not n.mappings:
                    add("error", "V007", n.name, "join without mapping (cross join not exercised)")
                for li, ri in n.mappings:
                    if li is None or ri is None or not (0 <= li < len(l.columns)) or not (0 <= ri < len(r.columns)):
                        add("error", "V009", n.name, f"mapping ({li},{ri}) does not point at elements of the input nodes")
                    elif l.columns[li].removed or r.columns[ri].removed:
                        add("error", "V009", n.name, "mapping points at a removed projection element")
            if (n.left_cardinality is None) != (n.right_cardinality is None):
                add("error", "V007", n.name, "set cardinality only completely (left and right)")
            names = [c.new_name for c in n.columns]
            dups = sorted({x for x in names if names.count(x) > 1})
            if dups:
                add("warning", "V007", n.name, f"duplicate column names in join {dups}; the following projection must rename/remove them")
        elif n.kind == ir.UNION:
            if not n.union_all:
                add("warning", "V008", n.name, "UNTESTED: union distinct is not exercised in the corpus")
            for jc, c in enumerate(n.columns):
                srcs = [(k, j) for k, i in enumerate(n.inputs) if i in by for j, ic in enumerate(by[i].columns) if ic.succ == jc and not ic.removed]
                if not srcs:
                    add("error", "V008", f"{n.name}.{c.new_name}", "no input element points at this union column")
        elif n.kind == ir.ENTITY:
            tc = n.src.type_code
            for c in n.columns:
                if c.native_type or c.allowed_expressions:
                    if tc == 9:
                        add("error", "V011", f"{n.name}.{c.new_name}", "local table as source (type 9) must not carry nativeDataType/allowedExpressions (remote tables only, type 8)")
                    elif tc in (3, 4, 35) and not getattr(n, "_warned_native", False):
                        n._warned_native = True
                        add("info", "V011", n.name, "view as source with nativeDataType columns: only valid if the source view itself passes through remote columns (take the value from a real export of the source)")
            if tc == 3 and not n.src.modification_date:
                add("info", "V011", n.name, "source view with timestamp 0 (earlier imports with 0/0 went through; prefer the real value from the source's export)")
            elif tc == 9 and not n.src.modification_date:
                add("warning", "V011", n.name, "source timestamp 0: DSP may report 'source has changed' when opening (take modificationDate/deploymentDate from a real export)")
            if not n.src.label:
                add("warning", "V011", n.name, "entity without label")
            for c in n.columns:
                if c.succ is None:
                    add("warning", "V002", f"{n.name}.{c.new_name}", "source column without successor (not used)")
                    break

    # --- types ---
    for n in view.nodes:
        for c in n.columns:
            w = f"{n.name}.{c.new_name}"
            if c.type == "cds.String" and not c.length and n.kind in (ir.OUTPUT, ir.CALC):
                add("warning", "V019", w, "string without length")
            if c.type == "cds.Decimal" and not c.precision:
                add("warning", "V019", w, "decimal without precision")
            if c.measure and c.type not in NUMERIC:
                add("warning", "V019", w, f"measure with non-numeric type {c.type}")

    # --- output / usage ---
    cols = out.columns
    name_ix = {c.new_name: i for i, c in enumerate(cols)}
    keys = [c for c in cols if c.key]
    usage = view.usage
    exp_cat = {"relational": None, "dimension": "DIMENSION", "fact": "SQLFACT", "fact_legacy": "FACT", "text": "TEXT",
               "hierarchy": "HIERARCHY", "hierarchy_dir": "HIERARCHY_WITH_DIRECTORY"}.get(usage)
    if out.category != exp_cat:
        add("error", "V009", out.name, f"dataCategory {out.category!r} does not match usage {usage!r} (expected {exp_cat!r})")
    if usage in ("dimension", "text", "hierarchy") and not keys:
        add("warning", "V009", out.name, f"{usage} view without key column")
    if usage == "text":
        if not any(c.label_element for c in keys):
            add("warning", "V009", out.name, "text view: key lacks labelElement (@ObjectModel.text.element); DSP warns 'exactly one key attribute with Text/Association'")
        if not any(c.semantic == "@Semantics.text" for c in cols):
            add("warning", "V009", out.name, "text view without column @Semantics.text")
        txt = [c.new_name for c in cols if c.semantic == "@Semantics.text"]
        if len(txt) > 1:
            add("warning", "V023", out.name, f"text view: {len(txt)} columns with @Semantics.text ({', '.join(txt)}); only the one registered at the key as text.element may carry it, otherwise DSP warns \"Unused 'Text' Column\" (semantic: null on the others)")
        if not any(c.semantic == "@Semantics.language" for c in cols):
            add("info", "V009", out.name, "text view without language column (@Semantics.language)")
    if usage == "hierarchy" and not out.hierarchies:
        add("error", "V013", out.name, "hierarchy view without ParentChildHierarchy")
    if usage in ("fact", "fact_legacy") and not any(c.measure for c in cols):
        add("warning", "V009", out.name, "fact view without measure")
    for h in out.hierarchies:
        for r in (h.parent, h.child):
            if r is not None and r not in name_ix:
                add("error", "V013", f"{out.name}/{h.name}", f"hierarchy column {r!r} not in output")
    if len(out.hierarchies) > 1:
        add("info", "V013", out.name, "several hierarchies on the output (confirmed in a live tenant)")
    for k in out.compound_key:
        if k not in name_ix:
            add("error", "V009", out.name, f"compoundKeySequence column {k!r} unknown")
    if out.representative_key and out.representative_key not in name_ix:
        add("error", "V009", out.name, f"representativeKey {out.representative_key!r} unknown")
    if (usage in ("dimension", "text", "hierarchy") and view.external is None):
        add("info", "V009", out.name, "consumption.external not set")

    # --- associations ---
    anames = [a.name for a in view.associations]
    if len(set(anames)) != len(anames):
        add("error", "V010", "", "association names not unique")
    dnames = [d.name for d in view.dim_nodes]
    for a in view.associations:
        w = f"assoc {a.name}"
        tcols = None
        if a.target_kind == "dim":
            d = view.dim_node(a.target)
            tcols = d.columns if d else None
        elif a.target_kind == "node" and a.target in by:
            tcols = by[a.target].columns
        elif a.target_kind == "dac":
            d = [x for x in view.dacs if x.name == a.target]
            tcols = d[0].columns if d else None
        if tcols is None:
            add("error", "V010", w, f"target {a.target!r} ({a.target_kind}) not present")
            continue
        if not a.mappings:
            add("error", "V010", w, "association without mapping")
        for s, t in a.mappings:
            if s is None or t is None or not (0 <= s < len(cols)) or not (0 <= t < len(tcols)):
                add("error", "V010", w, f"mapping ({s},{t}) invalid")
        if not any(c.foreign_key == a.name or c.foreign_text == a.name or c.foreign_hierarchy == a.name for c in cols) and a.target_kind != "dac":
            add("info", "V010", w, "no column refers to this association via foreignKey/foreignText/foreignHierarchy")
    for d in view.dim_nodes:
        if d.name not in {a.target for a in view.associations}:
            add("warning", "V010", f"dim {d.name}", "DimensionNode without association")
    for c in cols:
        for p, v in (("foreignKey", c.foreign_key), ("foreignText", c.foreign_text), ("foreignHierarchy", c.foreign_hierarchy)):
            if v and v not in anames and v not in {a.name for a in view.view_dacs}:
                add("error", "V010", f"{out.name}.{c.new_name}", f"{p} -> association {v!r} unknown")
    txt = {}
    for c in cols:
        if c.foreign_text:
            txt.setdefault(c.new_name, set()).add(c.foreign_text)
    # --- symbols/arrows ---
    for n in view.nodes:
        if n.symbol is None or len(n.arrows) != len(n.inputs):
            if strict_layout:
                add("error", "V015", n.name, "symbol or arrows missing")
            continue
        for k, (inp, a) in enumerate(zip(n.inputs, n.arrows)):
            s = by.get(inp)
            if s is None or s.symbol is None:
                continue
            pts = [tuple(float(x) for x in p.split(",")) for p in a.points.split()]
            from .layout import _w
            if abs(pts[0][0] - (s.symbol.x + _w(s))) > 0.6 or abs(pts[-1][0] - n.symbol.x) > 0.6:
                add("warning", "V015", f"{n.name}<-{inp}", "arrow endpoints do not lie on the symbol edges")
    # --- model ---
    for p in out.parameters:
        if not p.name:
            add("error", "V014", "", "parameter without name")
    # --- naming convention ---
    if naming is not None:
        for lvl, code, w, msg in check_view(view, naming):
            I.append(Issue(lvl, code, w, msg))
    return I


def _check_params(add, n, text: str, params: set) -> None:
    import re
    for m in re.finditer(r"(?<![A-Za-z0-9_'])(:[A-Za-z_][A-Za-z0-9_]*)", text):
        nm = m.group(1)[1:]
        if nm not in params:
            add("error", "V014", n.name, f"parameter :{nm} not defined as ViewParameter on the output")


def check_raw_refs(contents: dict) -> list[Issue]:
    """Raw check of the uiModel: every UUID reference must point to an object in ``contents``."""
    I = []

    def bad(oid, where, val):
        I.append(Issue("error", "V021", f"{contents[oid].get('classDefinition','?').rsplit('.',1)[-1]} {contents[oid].get('name','')}", f"{where}: reference {str(val)[:13]}... missing in contents"))
    for oid, o in contents.items():
        for k, v in o.items():
            if isinstance(v, str) and is_uuid(v) and v not in contents:
                bad(oid, k, v)
            elif isinstance(v, dict):
                for kk in v:
                    if is_uuid(kk) and kk not in contents:
                        bad(oid, k, kk)
    return I


def validate_csn(csn: dict, naming: Optional[NamingConfig] = None) -> list[Issue]:
    from . import parser
    I: list[Issue] = []
    defs = csn.get("definitions", {})
    eds = csn.get("editorSettings", {})
    for name, d in defs.items():
        if d.get("kind") == "entity" and "query" in d and name not in eds:
            I.append(Issue("warning", "V001", name, "no editorSettings.uiModel -> DSP imports this view as SQL view"))
    pkg = parser.parse_package(csn)
    for v in pkg.views:
        contents = parser.load_ui(csn["editorSettings"][v.name])
        I.extend(check_raw_refs(contents))
        for w in v.warnings:
            I.append(Issue("info", "P001", v.name, w))
        I.extend(validate_view(v, naming))
    return I
