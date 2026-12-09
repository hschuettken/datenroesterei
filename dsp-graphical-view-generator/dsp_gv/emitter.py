"""Emitter: IR -> CSN (``definitions`` + ``editorSettings.<View>.uiModel``).

``use_extra=False`` omits all untyped remainders (``extra`` fields); this measures
``roundtrip.coverage`` how many of the properties are known to the IR typing.
"""
from __future__ import annotations

import json
from typing import Any, Optional

from . import ir
from .ir import Column, View
from .props import (AI_KEYS, CLS, CM, COLUMN_PROPS, FONT, OUT_PROPS, SRC_PROPS, UI, uid)

USAGE_PATTERN = {
    "relational": ("DATA_STRUCTURE", ["DATA_STRUCTURE"]),
    "dimension": ("ANALYTICAL_DIMENSION", ["ANALYTICAL_DIMENSION"]),
    "fact": ("ANALYTICAL_FACT", ["DATA_STRUCTURE"]),
    "fact_legacy": ("ANALYTICAL_FACT", ["ANALYTICAL_PROVIDER", "ANALYTICAL_FACT"]),
    "text": ("LANGUAGE_DEPENDENT_TEXT", ["LANGUAGE_DEPENDENT_TEXT"]),
    "hierarchy": ("PARENT_CHILD_HIERARCHY_NODE_PROVIDER", ["PARENT_CHILD_HIERARCHY_NODE_PROVIDER"]),
    "hierarchy_dir": ("PARENT_CHILD_HIERARCHY_NODE_PROVIDER", ["PARENT_CHILD_HIERARCHY_NODE_PROVIDER"]),
}
# Output.dataCategory per usage (None = property missing)
USAGE_CATEGORY = {"relational": None, "dimension": "DIMENSION", "fact": "SQLFACT", "fact_legacy": "FACT",
                  "text": "TEXT", "hierarchy": "HIERARCHY", "hierarchy_dir": "HIERARCHY_WITH_DIRECTORY"}


def usage_of_definition(view: View, cdef: dict) -> None:
    pat = (cdef.get("@ObjectModel.modelingPattern") or {}).get("#")
    caps = [c.get("#") for c in cdef.get("@ObjectModel.supportedCapabilities", [])]
    cat = view.output.category
    usage = "relational"
    if pat == "ANALYTICAL_DIMENSION":
        usage = "dimension"
    elif pat == "ANALYTICAL_FACT":
        usage = "fact_legacy" if cat == "FACT" or "ANALYTICAL_PROVIDER" in caps else "fact"
    elif pat == "LANGUAGE_DEPENDENT_TEXT":
        usage = "text"
    elif pat == "PARENT_CHILD_HIERARCHY_NODE_PROVIDER":
        usage = "hierarchy_dir" if cat == "HIERARCHY_WITH_DIRECTORY" else "hierarchy"
    view.usage = usage
    dp, dc = USAGE_PATTERN[usage]
    view.pattern = pat if pat != dp else None
    view.capabilities = caps if caps != dc else None


# --------------------------------------------------------------------------
# uiModel
# --------------------------------------------------------------------------
def _ref(name: str) -> dict:
    return {"name": name}


class _Emit:
    def __init__(self, view: View, use_extra: bool):
        self.v = view
        self.vn = view.name
        self.x = use_extra
        self.c: dict[str, dict] = {}
        self.nidx = {n.name: i for i, n in enumerate(view.nodes)}
        self.didx = {d.name: i for i, d in enumerate(view.dim_nodes)}
        self.dacidx = {d.name: i for i, d in enumerate(view.dacs)}
        self.ctxid = {c.name: uid(self.vn, "ctx", i) for i, c in enumerate(view.contexts)}
        self.pnames: dict[str, str] = {}

    # --- IDs ---
    def nid(self, i): return uid(self.vn, "n", i)
    def eid(self, i, j): return uid(self.vn, "e", i, j)
    def did(self, i): return uid(self.vn, "d", i)
    def deid(self, i, j): return uid(self.vn, "de", i, j)
    def cid(self, i): return uid(self.vn, "dac", i)
    def ceid(self, i, j): return uid(self.vn, "dace", i, j)

    # --- Elements ---
    @staticmethod
    def _index(cols, name):
        for k, c in enumerate(cols):
            if c.new_name == name:
                return k
        raise KeyError(name)

    def emit_cols(self, cols: list, ids_fn, succ_node_idx: Optional[int]) -> dict:
        """Creates the element objects; returns the ``elements`` map."""
        elems = {}
        for j, col in enumerate(cols):
            o: dict[str, Any] = {"classDefinition": col.class_def or CLS + "Element"}
            for attr, prop in COLUMN_PROPS:
                v = getattr(col, attr)
                if v is not None and not (col.plain and attr == "new_name"):
                    o[prop] = v
            o.update(col.ai)
            for p, name in col.refs.items():
                o[p] = ids_fn(self._index(cols, name))
            if col.succ is not None and succ_node_idx is not None:
                o["successorElement"] = self.eid(succ_node_idx, col.succ)
            if self.x:
                o.update(col.extra)
            self.c[ids_fn(j)] = o
            elems[ids_fn(j)] = _ref(col.name)
        return elems

    # --- Hierarchies ---
    def hierarchies(self, owner: str, hs: list, cols: list, ids_fn) -> dict:
        out = {}
        for k, h in enumerate(hs):
            hid = uid(self.vn, "h", owner, k)
            if h.kind == "parent_child":
                o = {"classDefinition": CM + "ParentChildHierarchy", "name": h.name, "label": h.label}
                if h.parent is not None:
                    pj = self._index(cols, h.parent)
                    o["parentElement"] = {ids_fn(pj): _ref(cols[pj].name)}
                if h.child is not None:
                    cj = self._index(cols, h.child)
                    o["childElement"] = {ids_fn(cj): _ref(cols[cj].name)}
            else:
                lv = {}
                for l, ln in enumerate(h.levels):
                    lid = uid(self.vn, "lv", owner, k, l)
                    self.c[lid] = {"classDefinition": CM + "LevelElement", "indexOrder": l, "element": ids_fn(self._index(cols, ln))}
                    lv[lid] = {}
                o = {"classDefinition": CM + "LevelBasedHierarchy", "name": h.name, "label": h.label, "levels": lv}
            if self.x:
                o.update(h.extra)
            self.c[hid] = o
            out[hid] = _ref(h.name)
        return out

    def src_props(self, o: dict, si: ir.SourceInfo, owner: str, cols: list, ids_fn) -> None:
        for attr, prop in SRC_PROPS:
            v = getattr(si, attr)
            if v is not None:
                o[prop] = v
        if si.context is not None:
            o["context"] = self.ctxid[si.context]
        if si.representative_key is not None:
            o["representativeKey"] = ids_fn(self._index(cols, si.representative_key))
        if si.compound_key:
            o["compoundKeySequence"] = {ids_fn(self._index(cols, n)): _ref(cols[self._index(cols, n)].name) for n in si.compound_key}
        if si.hierarchies:
            o["hierarchies"] = self.hierarchies(owner, si.hierarchies, cols, ids_fn)
        o.update(si.props)

    # --- Overall ---
    def run(self) -> dict:
        v = self.v
        c = self.c
        # Contexts, types
        for i, cn in enumerate(v.contexts):
            o = {"classDefinition": CM + "Context", "name": cn.name, "label": cn.label, "crossSpace": {"space": cn.space, "schema": cn.schema}}
            if self.x:
                o.update(cn.extra)
            c[self.ctxid[cn.name]] = o
        tids = {}
        for i, t in enumerate(v.types):
            tid = uid(self.vn, "ty", i)
            o = {"classDefinition": CM + "SimpleType", "name": t.name, "label": t.label, "length": t.length, "precision": t.precision, "scale": t.scale}
            if self.x:
                o.update(t.extra)
            c[tid] = o
            tids[tid] = _ref(t.name)
        # Pipeline nodes
        succ_idx = {}
        for i, n in enumerate(v.nodes):
            s = v.successor(n)
            succ_idx[i] = self.nidx[s.name] if s is not None else None
        for i, n in enumerate(v.nodes):
            ids_fn = (lambda j, i=i: self.eid(i, j))
            o: dict[str, Any] = {"classDefinition": CLS + ir.CLASS_OF_KIND[n.kind], "name": n.orig_name or n.name}
            if n.kind == ir.ENTITY:
                self.src_props(o, n.src, f"n{i}", n.columns, ids_fn)
                if n.params:
                    ps = {}
                    for k, p in enumerate(n.params):
                        pid = uid(self.vn, "ep", i, k)
                        po = {"classDefinition": CM + "Parameter", "name": p.name, "label": p.label}
                        for a, pr in (("dtype", "dataType"), ("length", "length"), ("precision", "precision"), ("scale", "scale")):
                            if getattr(p, a) is not None:
                                po[pr] = getattr(p, a)
                        if p.target:
                            po["targetParameter"] = uid(self.vn, "vp", p.target)
                        if self.x:
                            po.update(p.extra)
                        c[pid] = po
                        ps[pid] = _ref(p.name)
                    o["parameters"] = ps
            elif n.kind == ir.PROJECTION:
                if self.x:
                    o.update(n.extra)
            elif n.kind == ir.FILTER:
                o["condition"] = n.condition
            elif n.kind == ir.AGGREGATION:
                o["condition"] = n.condition
            elif n.kind == ir.JOIN:
                if n.join_type is not None:
                    o["type"] = n.join_type
                if n.left_cardinality is not None:
                    o["leftCardinality"] = n.left_cardinality
                if n.right_cardinality is not None:
                    o["rightCardinality"] = n.right_cardinality
                li, ri = self.nidx[n.inputs[0]], self.nidx[n.inputs[1]]
                o["leftInput"] = self.nid(li)
                o["rightInput"] = self.nid(ri)
                mp = {}
                for k, (a, b) in enumerate(n.mappings):
                    mid = uid(self.vn, "jm", i, k)
                    mo = {"classDefinition": CM + "ElementMapping"}
                    if a is not None:
                        mo["source"] = self.eid(li, a)
                    if b is not None:
                        mo["target"] = self.eid(ri, b)
                    c[mid] = mo
                    mp[mid] = {}
                o["mappings"] = mp
            elif n.kind == ir.UNION:
                o["isUnionAll"] = n.union_all
            elif n.kind == ir.OUTPUT:
                for attr, prop in OUT_PROPS:
                    val = getattr(n, attr)
                    if val is not None:
                        o[prop] = val
                o.update(n.props)
                if n.compound_key:
                    o["compoundKeySequence"] = {ids_fn(self._index(n.columns, k)): _ref(n.columns[self._index(n.columns, k)].name) for k in n.compound_key}
                if n.representative_key is not None:
                    o["representativeKey"] = ids_fn(self._index(n.columns, n.representative_key))
                if n.hierarchy_name_column is not None:
                    o["hierarchyNameColumn"] = ids_fn(self._index(n.columns, n.hierarchy_name_column))
                if n.hierarchies:
                    o["hierarchies"] = self.hierarchies(f"n{i}", n.hierarchies, n.columns, ids_fn)
                if n.hierarchy_with_directory is not None:
                    o["hierarchyWithDirectory"] = n.hierarchy_with_directory
                if n.parameters:
                    ps = {}
                    for k, p in enumerate(n.parameters):
                        pid = uid(self.vn, "vp", p.name)
                        po = {"classDefinition": CLS + "ViewParameter", "name": p.name}
                        if p.label is not None:
                            po["label"] = p.label
                        if p.dtype is not None:
                            po["dataType"] = p.dtype
                        po.update({"length": p.length, "precision": p.precision, "scale": p.scale})
                        for a, pr in (("default", "default"), ("default_value", "defaultValue"), ("value", "value")):
                            if getattr(p, a) is not None:
                                po[pr] = getattr(p, a)
                        if p.value_help is not None:
                            vid = uid(self.vn, "vh", p.name)
                            c[vid] = {"classDefinition": CM + "ReferenceEntity", **p.value_help}
                            po["valueHelpDefinition"] = vid
                        if p.source is not None:
                            en = self.nidx[p.source[0]]
                            for k2, ep in enumerate(v.nodes[en].params):
                                if ep.name == p.source[1]:
                                    po["sourceParameter"] = uid(self.vn, "ep", en, k2)
                        if self.x:
                            po.update(p.extra)
                        c[pid] = po
                        ps[pid] = _ref(p.name)
                    o["parameters"] = ps
                am = {uid(self.vn, "as", k): _ref(a.name) for k, a in enumerate(v.associations) if a.at_output}
                am.update({uid(self.vn, "vd", k): _ref(a.name) for k, a in enumerate(v.view_dacs) if a.at_assoc_output})
                if am:
                    o["associations"] = am
                if v.view_dacs:
                    o["viewDataAccessControls"] = {uid(self.vn, "vd", k): _ref(a.name) for k, a in enumerate(v.view_dacs)}
            if succ_idx[i] is not None and n.kind != ir.OUTPUT:
                o["successorNode"] = self.nid(succ_idx[i])
            o["elements"] = self.emit_cols(n.columns, ids_fn, succ_idx[i])
            c[self.nid(i)] = o

        # DimensionNodes
        for i, d in enumerate(v.dim_nodes):
            ids_fn = (lambda j, i=i: self.deid(i, j))
            o = {"classDefinition": CLS + "DimensionNode", "name": d.name}
            self.src_props(o, d.src, f"d{i}", d.columns, ids_fn)
            o["elements"] = self.emit_cols(d.columns, ids_fn, None)
            if self.x:
                o.update(d.extra)
            c[self.did(i)] = o
        # DACs
        for i, d in enumerate(v.dacs):
            o = {"classDefinition": CM + "DataAccessControl", "name": d.name, "label": d.label}
            o.update(d.props)
            o["elements"] = self.emit_cols(d.columns, (lambda j, i=i: self.ceid(i, j)), None)
            c[self.cid(i)] = o
        # Associations
        out_i = self.nidx[v.output.name]
        for k, a in enumerate(v.associations):
            if a.target_kind == "dim":
                ti = self.didx[a.target]; tid = self.did(ti); tfn = (lambda j, ti=ti: self.deid(ti, j))
            elif a.target_kind == "dac":
                ti = self.dacidx[a.target]; tid = self.cid(ti); tfn = (lambda j, ti=ti: self.ceid(ti, j))
            else:
                ti = self.nidx[a.target]; tid = self.nid(ti); tfn = (lambda j, ti=ti: self.eid(ti, j))
            mp = {}
            for m, (s, t) in enumerate(a.mappings):
                mid = uid(self.vn, "am", k, m)
                mo = {"classDefinition": CM + "ElementMapping"}
                if s is not None:
                    mo["source"] = self.eid(out_i, s)
                if t is not None:
                    mo["target"] = tfn(t)
                c[mid] = mo
                mp[mid] = {}
            o = {"classDefinition": CLS + "Association", "name": a.name, "label": a.label, "source": self.nid(out_i), "target": tid, "mappings": mp}
            if self.x:
                o.update(a.extra)
            c[uid(self.vn, "as", k)] = o
        for k, a in enumerate(v.view_dacs):
            di = self.dacidx[a.dac]
            mp = {}
            for m, (s, t) in enumerate(a.mappings):
                mid = uid(self.vn, "vdm", k, m)
                mo = {"classDefinition": CM + "ElementMapping"}
                if s is not None:
                    mo["source"] = self.eid(out_i, s)
                if t is not None:
                    mo["target"] = self.ceid(di, t)
                c[mid] = mo
                mp[mid] = {}
            o = {"classDefinition": CM + "ViewDataAccessControl", "name": a.name}
            if a.label is not None:
                o["label"] = a.label
            o.update({"view": self.nid(out_i), "dataAccessControl": self.cid(di), "mappings": mp})
            if self.x:
                o.update(a.extra)
            c[uid(self.vn, "vd", k)] = o

        # Symbols
        syms: dict[str, dict] = {}
        symid = {}
        for i, n in enumerate(v.nodes):
            sid = uid(self.vn, "s", i)
            symid[n.name] = sid
            s = n.symbol
            o = {"classDefinition": UI + ir.SYMBOL_OF_KIND[n.kind], "x": s.x, "y": s.y, "object": self.nid(i)}
            o.update(s.props)
            c[sid] = o
            syms[sid] = {"name": s.props["name"]} if (n.kind == ir.ENTITY and "name" in s.props) else {}
        for i, n in enumerate(v.nodes):
            for k, (inp, a) in enumerate(zip(n.inputs, n.arrows)):
                aid = uid(self.vn, "a", i, k)
                o = {"classDefinition": UI + "AssociationSymbol", "points": a.points, "sourceSymbol": symid[inp], "targetSymbol": symid[n.name]}
                o.update(a.props)
                if a.has_object:
                    o["object"] = self.nid(i)
                if a.is_left_input is not None:
                    o["isLeftInput"] = a.is_left_input
                c[aid] = o
                syms[aid] = {}
        for k, raw in enumerate(v.extra_symbols):
            xid = uid(self.vn, "xs", k)
            c[xid] = dict(raw)
            syms[xid] = {}
        dia = uid(self.vn, "dia")
        c[dia] = {"classDefinition": UI + "Diagram", "symbols": syms}

        # Model
        m: dict[str, Any] = {"classDefinition": CLS + "Model", "name": v.name, "label": v.label}
        for attr, prop in (("modification_date", "modificationDate"), ("deployment_date", "deploymentDate"), ("object_status", "#objectStatus")):
            val = getattr(v.model, attr)
            if val is not None:
                m[prop] = val
        m["output"] = self.nid(out_i)
        nodes = {self.nid(i): _ref(n.orig_name or n.name) for i, n in enumerate(v.nodes)}
        nodes.update({self.did(i): _ref(d.name) for i, d in enumerate(v.dim_nodes) if d.listed})
        nodes.update({self.cid(i): _ref(d.name) for i, d in enumerate(v.dacs) if d.listed})
        m["nodes"] = nodes
        m["diagrams"] = {dia: {}}
        am = {uid(self.vn, "as", k): _ref(a.name) for k, a in enumerate(v.associations) if a.in_model}
        am.update({uid(self.vn, "vd", k): _ref(a.name) for k, a in enumerate(v.view_dacs) if a.at_assoc_model})
        if am:
            m["associations"] = am
        if v.contexts:
            m["contexts"] = {self.ctxid[cn.name]: _ref(cn.name) for cn in v.contexts}
        if tids:
            m["types"] = tids
        if self.x:
            m.update(v.model.extra)
        c[uid(self.vn, "model")] = m
        return c


def emit_ui(view: View, use_extra: bool = True) -> dict:
    from .layout import ensure_layout
    ensure_layout(view)
    return _Emit(view, use_extra).run()


# --------------------------------------------------------------------------
# Definition (CSN)
# --------------------------------------------------------------------------
def _ann_element(col: Column, cols: list) -> dict:
    """uiModel output column -> CSN element (spec 6.1)."""
    e: dict[str, Any] = {}
    e["@EndUserText.label"] = col.label
    e["type"] = col.type
    if col.length:
        e["length"] = col.length
    if col.precision:
        e["precision"] = col.precision
        e["scale"] = col.scale or 0
    if col.key:
        e["key"] = True
    if col.not_null:
        e["notNull"] = True
    if col.dimension:
        e["@Analytics.dimension"] = True
    if col.measure:
        e["@AnalyticsDetails.measureType"] = {"#": "BASE"}
        if col.aggregation:
            e["@Aggregation.default"] = {"#": col.aggregation}
    if col.foreign_key:
        e["@ObjectModel.foreignKey.association"] = {"=": col.foreign_key}
    if col.foreign_text:
        e["@ObjectModel.text.association"] = {"=": col.foreign_text}
    if col.foreign_hierarchy:
        e["@ObjectModel.hierarchy.association"] = {"=": col.foreign_hierarchy}
    if col.label_element:
        e["@ObjectModel.text.element"] = [{"=": _name_of(cols, col.label_element)}]
    if col.semantic:
        ue = col.refs.get("unitTypeElement")
        e[col.semantic] = {"=": _name_of(cols, ue)} if ue else True
    if col.visible is False:
        e["@Analytics.hidden"] = True
    if col.native_type:
        e["@DataWarehouse.native.dataType"] = col.native_type
    if col.allowed_expressions:
        e["@DataWarehouse.capabilities.filter.allowedExpressions"] = col.allowed_expressions
    return e


def _target_cols(view: View, a) -> list:
    if a.target_kind == "dim":
        return view.dim_node(a.target).columns
    if a.target_kind == "dac":
        return [d for d in view.dacs if d.name == a.target][0].columns
    return view.node(a.target).columns


def _name_of(cols: list, new_name: str) -> str:
    return new_name


def derive_definition(view: View, use_extra: bool = True, with_query: bool = True, lenient_query: bool = False) -> dict:
    out = view.output
    d: dict[str, Any] = {"kind": "entity"}
    d["@EndUserText.label"] = view.label
    pat, caps = USAGE_PATTERN[view.usage]
    d["@ObjectModel.modelingPattern"] = {"#": view.pattern or pat}
    d["@ObjectModel.supportedCapabilities"] = [{"#": c} for c in (view.capabilities or caps)]
    if view.external is not None:
        d["@DataWarehouse.consumption.external"] = view.external
    if view.comment is not None:
        d["@DataWarehouse.comment"] = view.comment
    if view.tags is not None:
        d["@DataWarehouse.businessDefinition.tags"] = view.tags
    if out.compound_key and view.usage not in ("fact", "fact_legacy"):   # facts keep the order only in the uiModel
        d["@DataWarehouse.compoundKeySequence"] = [{"=": k} for k in out.compound_key]
    if out.representative_key:
        d["@ObjectModel.representativeKey"] = {"=": out.representative_key}
    pc = [h for h in out.hierarchies if h.kind == "parent_child"]
    if out.hierarchy_with_directory is not None:
        d["@Hierarchy.parentChild"] = out.hierarchy_with_directory
    elif pc:
        d["@Hierarchy.parentChild"] = [{"name": h.name, "label": h.label,
                                         "recurse": {"parent": [{"=": h.parent}], "child": [{"=": h.child}]}} for h in pc]
    if view.dac_usage is not None:
        d["@DataWarehouse.dataAccessControl.usage"] = view.dac_usage
    if out.parameters:
        ps = {}
        for p in out.parameters:
            pd: dict[str, Any] = {}
            if p.label is not None:
                pd["@EndUserText.label"] = p.label
            pd["type"] = p.dtype or "cds.String"
            if p.length:
                pd["length"] = p.length
            if p.precision:
                pd["precision"] = p.precision
                pd["scale"] = p.scale
            dv = p.default_value if p.default_value not in (None, "") else None
            if dv is not None:
                pd["default"] = {"val": dv} if False else dv
            if p.value_help and p.value_help.get("entityName"):
                pd["@Consumption.valueHelpDefinition"] = [{"entity": {"name": p.value_help.get("entityName"), "element": p.value_help.get("elementName")}}]
            ps[p.name] = pd
        d["params"] = ps
    elems: dict[str, Any] = {}
    for col in out.columns:
        elems[col.new_name] = _ann_element(col, out.columns)
    for a in view.associations:
        on: list = []
        tcols = _target_cols(view, a)
        for s, t in a.mappings:
            if s is None or t is None:
                continue
            if on:
                on.append("and")
            on += [{"ref": [out.columns[s].new_name]}, "=", {"ref": [a.name, tcols[t].new_name]}]
        elems[a.name] = {"type": "cds.Association", "on": on, "target": a.target, "@EndUserText.label": a.label}
    if use_extra:
        for n, ks in view.elem_suppress.items():
            if ks is None:
                elems.pop(n, None)
            elif n in elems:
                for k in ks:
                    elems[n].pop(k, None)
        for n, ex in view.elem_extra.items():
            elems.setdefault(n, {}).update(ex)
    d["elements"] = elems
    if with_query:
        q = view.query
        if q is None:
            from .query import QueryError, build_query
            try:
                q = build_query(view)
            except QueryError as ex:
                if not lenient_query:
                    raise QueryError(f"{view.name}: {ex}") from None
                q = {"error": str(ex)}
        d["query"] = q
    if view.meta is not None:
        d["_meta"] = view.meta
    if use_extra:
        for k in view.def_suppress:
            d.pop(k, None)
        d.update(view.def_extra)
    return d


def emit_view(view: View, use_extra: bool = True, lenient_query: bool = False) -> tuple[dict, dict]:
    """-> (definition, editorSettings entry)."""
    cdef = derive_definition(view, use_extra, lenient_query=lenient_query)
    entry = {"editor": dict(view.editor), "uiModel": json.dumps({"contents": emit_ui(view, use_extra)}, separators=(",", ":"), ensure_ascii=False)}
    return cdef, entry


def emit_package(pkg: ir.Package, use_extra: bool = True) -> dict:
    csn: dict[str, Any] = {"definitions": {}, "editorSettings": {}}
    csn["definitions"].update(pkg.defs_extra)
    for v in pkg.views:
        cdef, entry = emit_view(v, use_extra)
        csn["definitions"][v.name] = cdef
        csn["editorSettings"][v.name] = entry
    csn["editorSettings"].update(pkg.editor_extra)
    csn.update(pkg.top_extra)
    return csn
