"""Parser: CSN file (definitions + editorSettings.<View>.uiModel) -> IR."""
from __future__ import annotations

import json
from typing import Any, Optional

from . import ir
from .ir import (AggregationNode, Arrow, Association, CalcNode, Column, Context, DacNode, DimensionNode,
                 EntityNode, EntityParam, FilterNode, Hierarchy, JoinNode, ModelInfo, OutputNode, Package,
                 ProjectionNode, SimpleType, SourceInfo, Symbol, UnionNode, View, ViewDac, ViewParameter)
from .props import (AI_KEYS, CLS, CM, COLUMN_HANDLED, COLUMN_PROPS, COLUMN_REF_PROPS, MODEL_HANDLED, MODEL_PROPS,
                    OUT_HANDLED, OUT_PROPS, SRC_HANDLED, SRC_PROPS, UI)

NODE_CLASSES = {CLS + c: k for k, c in ir.CLASS_OF_KIND.items()}


class ParseError(ValueError):
    pass


def _short(cls: str) -> str:
    return cls.rsplit(".", 1)[-1]


def load_ui(entry: dict) -> dict:
    ui = entry.get("uiModel")
    if isinstance(ui, str):
        ui = json.loads(ui)
    if not isinstance(ui, dict) or "contents" not in ui:
        raise ParseError("uiModel without 'contents'")
    return ui["contents"]


class _Ctx:
    """Helper structure while parsing a view."""

    def __init__(self, name: str, contents: dict):
        self.name = name
        self.c = contents
        self.owner: dict[str, tuple[str, int]] = {}   # element ID -> (owner ID, index)
        self.warn: list[str] = []
        for oid, o in contents.items():
            for i, eid in enumerate((o.get("elements") or {}) if isinstance(o.get("elements"), dict) else []):
                self.owner[eid] = (oid, i)

    def cls(self, oid: str) -> str:
        return _short(self.c[oid]["classDefinition"])

    def col_name(self, eid: str) -> Optional[str]:
        """new_name of the column with this element ID."""
        if eid not in self.owner:
            return None
        oid, i = self.owner[eid]
        cols = self.c[oid].get("elements", {})
        e = self.c[list(cols)[i]]
        return e.get("newName", e.get("name"))

    def col_idx(self, eid: Optional[str]) -> Optional[int]:
        if eid is None or eid not in self.owner:
            return None
        return self.owner[eid][1]


def _parse_column(cx: _Ctx, eid: str, oid: str) -> Column:
    o = cx.c[eid]
    kw: dict[str, Any] = {}
    for attr, prop in COLUMN_PROPS:
        if prop in o:
            kw[attr] = o[prop]
        elif attr in ("length", "precision", "scale"):
            kw[attr] = None
        elif attr in ("name", "new_name"):
            kw[attr] = o.get("newName", o.get("name", ""))
        elif attr == "label":
            kw[attr] = ""
    ai = {k: o[k] for k in AI_KEYS if k in o}
    refs = {}
    for p in COLUMN_REF_PROPS:
        if p in o:
            r = o[p]
            if r in cx.owner and cx.owner[r][0] == oid:
                refs[p] = cx.col_name(r)
            else:
                cx.warn.append(f"Element {o.get('newName')}: {p} points outside the node")
    extra = {k: v for k, v in o.items() if k not in COLUMN_HANDLED}
    cd = o.get("classDefinition", "")
    col = Column(ai=ai, refs=refs, extra=extra, plain=("newName" not in o), class_def=(None if cd == CLS + "Element" else cd), **kw)
    # reference properties that could not be resolved stay raw in extra
    for p in COLUMN_REF_PROPS:
        if p in o and p not in refs:
            col.extra[p] = o[p]
    se = o.get("successorElement")
    if se is not None:
        col.succ = cx.col_idx(se)
        if col.succ is None:
            cx.warn.append(f"Element {col.new_name}: successorElement unknown")
    return col


def _parse_columns(cx: _Ctx, oid: str) -> list:
    els = cx.c[oid].get("elements") or {}
    return [_parse_column(cx, eid, oid) for eid in els]


def _parse_hierarchy(cx: _Ctx, hid: str) -> Hierarchy:
    h = cx.c[hid]
    cls = _short(h["classDefinition"])
    extra = {k: v for k, v in h.items() if k not in ("classDefinition", "name", "label", "parentElement", "childElement", "levels")}
    if cls == "ParentChildHierarchy":
        pe = [cx.col_name(e) for e in h.get("parentElement", {})]
        ce = [cx.col_name(e) for e in h.get("childElement", {})]
        return Hierarchy(kind="parent_child", name=h["name"], label=h.get("label", ""),
                         parent=pe[0] if pe else None, child=ce[0] if ce else None, extra=extra)
    if cls == "LevelBasedHierarchy":
        lv = []
        for lid in h.get("levels", {}):
            le = cx.c[lid]
            lv.append((le.get("indexOrder", 0), cx.col_name(le.get("element"))))
        lv.sort(key=lambda t: t[0])
        return Hierarchy(kind="level", name=h["name"], label=h.get("label", ""), levels=[n for _, n in lv], extra=extra)
    raise ParseError(f"Unknown hierarchy class {cls}")


def _parse_src(cx: _Ctx, oid: str, ctxnames: dict) -> SourceInfo:
    o = cx.c[oid]
    kw = {attr: o[p] for attr, p in SRC_PROPS if p in o}
    si = SourceInfo(**kw)
    if "type" not in o:
        si.type_code = None
    if "dataCategory" not in o:
        si.category = None
    for attr, p in SRC_PROPS:
        if p not in o and attr in ("modification_date", "deployment_date"):
            setattr(si, attr, None)
    if "#objectStatus" not in o:
        si.object_status = None
    if "context" in o:
        si.context = ctxnames.get(o["context"])
    if "representativeKey" in o:
        si.representative_key = cx.col_name(o["representativeKey"])
    if "compoundKeySequence" in o:
        si.compound_key = [cx.col_name(e) for e in o["compoundKeySequence"]]
    if "hierarchies" in o:
        si.hierarchies = [_parse_hierarchy(cx, h) for h in o["hierarchies"]]
    si.props = {k: v for k, v in o.items() if k not in SRC_HANDLED}
    return si


def _sym_props(s: dict) -> dict:
    return {k: v for k, v in s.items() if k not in ("classDefinition", "object", "x", "y")}


def parse_ui(name: str, entry: dict) -> View:
    """uiModel -> View (without the definition part)."""
    contents = load_ui(entry)
    cx = _Ctx(name, contents)
    c = contents
    models = [k for k, v in c.items() if v["classDefinition"] == CLS + "Model"]
    if len(models) != 1:
        raise ParseError(f"{len(models)} Model objects")
    mid = models[0]
    m = c[mid]
    view = View(name=m.get("name", name), label=m.get("label", ""))
    view.editor = dict(entry.get("editor", {}))
    kw = {attr: m[p] for attr, p in MODEL_PROPS if p in m}
    view.model = ModelInfo(**kw, extra={k: v for k, v in m.items() if k not in MODEL_HANDLED})
    for attr, p in MODEL_PROPS:
        if p not in m:
            setattr(view.model, attr, None)

    # Contexts / types
    ctxnames: dict[str, str] = {}
    for cid, cn in c.items():
        if cn["classDefinition"] == CM + "Context":
            ctxnames[cid] = cn["name"]
            cs = cn.get("crossSpace", {})
            view.contexts.append(Context(name=cn["name"], label=cn.get("label", ""), space=cs.get("space", ""), schema=cs.get("schema", ""),
                                         extra={k: v for k, v in cn.items() if k not in ("classDefinition", "name", "label", "crossSpace")}))
    for tid, tn in c.items():
        if tn["classDefinition"] == CM + "SimpleType":
            view.types.append(SimpleType(name=tn["name"], label=tn.get("label", ""), length=tn.get("length", 0), precision=tn.get("precision", 0),
                                         scale=tn.get("scale", 0), extra={k: v for k, v in tn.items() if k not in ("classDefinition", "name", "label", "length", "precision", "scale")}))

    # Nodes
    pipe_ids = [i for i in m.get("nodes", {}) if i in c and c[i]["classDefinition"] in NODE_CLASSES]
    # nodes not listed in Model.nodes but attached to the graph (should not happen)
    for i, o in c.items():
        if o["classDefinition"] in NODE_CLASSES and i not in pipe_ids:
            pipe_ids.append(i)
            cx.warn.append(f"node {o.get('name')} missing from Model.nodes")
    # Symbols and arrows
    sym_of: dict[str, str] = {}      # node ID -> symbol ID
    free_symbols = []
    for sid, s in c.items():
        if s["classDefinition"].startswith(UI) and "Symbol" in s["classDefinition"] and not s["classDefinition"].endswith("AssociationSymbol"):
            if "object" in s and s["object"] in c:
                sym_of[s["object"]] = sid
            else:
                free_symbols.append(s)
    arrows_to: dict[str, list] = {}  # target node ID -> [(source node ID, Arrow object)]
    node_of_sym = {v: k for k, v in sym_of.items()}
    free_arrows = []
    for aid, a in c.items():
        if a["classDefinition"] == UI + "AssociationSymbol":
            s, t = node_of_sym.get(a.get("sourceSymbol")), node_of_sym.get(a.get("targetSymbol"))
            if s and t:
                arrows_to.setdefault(t, []).append((s, a))
            else:
                free_arrows.append(a)
    view.extra_symbols = [dict(s) for s in free_symbols] + [dict(a) for a in free_arrows]

    # Inputs per node
    succ_of = {i: c[i].get("successorNode") for i in pipe_ids}
    inputs: dict[str, list] = {}
    for i in pipe_ids:
        o = c[i]
        if o["classDefinition"] == CLS + "Join":
            inputs[i] = [o["leftInput"], o["rightInput"]]
        else:
            preds = [p for p in pipe_ids if succ_of.get(p) == i]
            arr = arrows_to.get(i, [])
            if len(preds) > 1 and arr:
                def ykey(p):
                    for s, a in arr:
                        if s == p:
                            try:
                                return float(a["points"].split()[-1].split(",")[1])
                            except Exception:
                                return 0.0
                    return 0.0
                preds.sort(key=ykey)
            inputs[i] = preds
    name_of = {i: c[i].get("name") for i in pipe_ids}
    if len(set(name_of.values())) != len(name_of):
        # duplicate node names (e.g. two entities of the same source): make unique, inputs stay resolvable
        seen: dict[str, int] = {}
        for i in pipe_ids:
            n = name_of[i]
            seen[n] = seen.get(n, 0) + 1
            if seen[n] > 1:
                name_of[i] = f"{n}#{seen[n]}"
                cx.warn.append(f"duplicate node name {n}: {name_of[i]}")
    id_to_name = dict(name_of)

    nodes: list = []
    for i in pipe_ids:
        o = c[i]
        kind = NODE_CLASSES[o["classDefinition"]]
        cols = _parse_columns(cx, i)
        base = dict(name=name_of[i], columns=cols, inputs=[id_to_name[p] for p in inputs[i]],
                    orig_name=(o.get("name") if name_of[i] != o.get("name") else None))
        if kind == ir.ENTITY:
            n = EntityNode(**base, src=_parse_src(cx, i, ctxnames))
            for pid in o.get("parameters", {}):
                p = c[pid]
                n.params.append(EntityParam(name=p["name"], label=p.get("label", ""), dtype=p.get("dataType"), length=p.get("length"),
                                            precision=p.get("precision"), scale=p.get("scale"),
                                            extra={k: v for k, v in p.items() if k not in ("classDefinition", "name", "label", "dataType", "length", "precision", "scale", "targetParameter")}))
        elif kind == ir.PROJECTION:
            n = ProjectionNode(**base, extra={k: v for k, v in o.items() if k not in ("classDefinition", "name", "elements", "successorNode")})
        elif kind == ir.FILTER:
            n = FilterNode(**base, condition=o.get("condition", ""))
        elif kind == ir.CALC:
            n = CalcNode(**base)
        elif kind == ir.AGGREGATION:
            n = AggregationNode(**base, condition=o.get("condition", ""))
        elif kind == ir.JOIN:
            n = JoinNode(**base, join_type=o.get("type"), left_cardinality=o.get("leftCardinality"), right_cardinality=o.get("rightCardinality"))
            for mid_ in o.get("mappings", {}):
                mo = c[mid_]
                n.mappings.append((cx.col_idx(mo.get("source")), cx.col_idx(mo.get("target"))))
                if len(mo) > 3:
                    cx.warn.append("ElementMapping with unknown properties")
        elif kind == ir.UNION:
            n = UnionNode(**base, union_all=o.get("isUnionAll", True))
        else:
            n = OutputNode(**base)
            kw = {a: o[p] for a, p in OUT_PROPS if p in o}
            for a, p in OUT_PROPS:
                setattr(n, a, kw.get(a))
            if "representativeKey" in o:
                n.representative_key = cx.col_name(o["representativeKey"])
            if "hierarchyNameColumn" in o:
                n.hierarchy_name_column = cx.col_name(o["hierarchyNameColumn"])
            n.compound_key = [cx.col_name(e) for e in o.get("compoundKeySequence", {})]
            n.hierarchies = [_parse_hierarchy(cx, h) for h in o.get("hierarchies", {})]
            if "hierarchyWithDirectory" in o:
                n.hierarchy_with_directory = o["hierarchyWithDirectory"]
            n.props = {k: v for k, v in o.items() if k not in OUT_HANDLED and k != "successorNode"}
            for pid in o.get("parameters", {}):
                n.parameters.append(_parse_view_param(cx, pid, id_to_name))
        # Symbol and arrows
        if i in sym_of:
            s = c[sym_of[i]]
            n.symbol = Symbol(x=s["x"], y=s["y"], props=_sym_props(s))
        ars = arrows_to.get(i, [])
        for p in inputs[i]:
            hit = [a for s, a in ars if s == p]
            if hit:
                a = hit[0]
                n.arrows.append(Arrow(points=a["points"], has_object="object" in a, is_left_input=a.get("isLeftInput"),
                                      props={k: v for k, v in a.items() if k not in ("classDefinition", "points", "sourceSymbol", "targetSymbol", "object", "isLeftInput")}))
            else:
                n.arrows.append(None)
        if any(a is None for a in n.arrows):
            n.arrows = []   # incomplete: layout is recomputed
            n.symbol = n.symbol
        nodes.append(n)
    view.nodes = nodes
    # Source parameter links (EntityParam.target)
    pid_info: dict[str, tuple] = {}
    for i in pipe_ids:
        o = c[i]
        for pid in o.get("parameters", {}) if o["classDefinition"] == CLS + "Entity" else {}:
            pid_info[pid] = (id_to_name[i], c[pid]["name"])
    for n in nodes:
        if n.kind == ir.ENTITY:
            oid = [k for k, v in id_to_name.items() if v == n.name][0]
            for pid, ep in zip(c[oid].get("parameters", {}), n.params):
                t = c[pid].get("targetParameter")
                if t in c:
                    ep.target = c[t]["name"]

    # DimensionNodes, DACs
    dim_ids = [i for i in m.get("nodes", {}) if i in c and c[i]["classDefinition"] == CLS + "DimensionNode"]
    dac_ids = [i for i in m.get("nodes", {}) if i in c and c[i]["classDefinition"] == CM + "DataAccessControl"]
    for i, o in c.items():       # not listed in Model.nodes
        if o["classDefinition"] == CLS + "DimensionNode" and i not in dim_ids:
            dim_ids.append(i); cx.warn.append(f"DimensionNode {o.get('name')} missing from Model.nodes")
        if o["classDefinition"] == CM + "DataAccessControl" and i not in dac_ids:
            dac_ids.append(i); cx.warn.append(f"DAC {o.get('name')} missing from Model.nodes")
    for i in dim_ids:
        o = c[i]
        d = DimensionNode(name=o["name"], columns=_parse_columns(cx, i), src=_parse_src(cx, i, ctxnames), listed=i in m.get("nodes", {}))
        view.dim_nodes.append(d)
    for i in dac_ids:
        o = c[i]
        view.dacs.append(DacNode(name=o["name"], label=o.get("label", ""), columns=_parse_columns(cx, i), listed=i in m.get("nodes", {}),
                                 props={k: v for k, v in o.items() if k not in ("classDefinition", "name", "label", "elements")}))
    id_to_dim = {i: c[i]["name"] for i in dim_ids}
    id_to_dac = {i: c[i]["name"] for i in dac_ids}

    # Output: associations, ViewDACs
    out_id = m["output"]
    oo = c[out_id]
    out = view.output
    assoc_ids = list(oo.get("associations", {}))
    for i in m.get("associations", {}):
        if i in c and i not in assoc_ids:
            assoc_ids.append(i)
    for i, o in c.items():
        if o["classDefinition"] == CLS + "Association" and i not in assoc_ids:
            assoc_ids.append(i)
            cx.warn.append(f"Association {o.get('name')} listed neither on Output nor in Model")
    assoc_ids = [i for i in assoc_ids if c[i]["classDefinition"] == CLS + "Association"]
    for aid in assoc_ids:
        a = c[aid]
        t = a.get("target")
        tkind = "dim" if t in id_to_dim else "node" if t in id_to_name else "dac" if t in id_to_dac else "dim"
        tname = id_to_dim.get(t) or id_to_name.get(t) or id_to_dac.get(t) or ""
        am = []
        for mid_ in a.get("mappings", {}):
            mo = c[mid_]
            am.append((cx.col_idx(mo.get("source")), cx.col_idx(mo.get("target"))))
        view.associations.append(Association(name=a["name"], label=a.get("label", ""), target=tname, target_kind=tkind, mappings=am,
                                             at_output=aid in oo.get("associations", {}), in_model=aid in m.get("associations", {}),
                                             extra={k: v for k, v in a.items() if k not in ("classDefinition", "name", "label", "source", "target", "mappings")}))
        if a.get("source") != out_id:
            cx.warn.append(f"Association {a['name']}: source is not the Output")
    for vid in oo.get("viewDataAccessControls", {}):
        v = c[vid]
        mp = []
        for mid_ in v.get("mappings", {}):
            mo = c[mid_]
            mp.append((cx.col_idx(mo.get("source")), cx.col_idx(mo.get("target"))))
        view.view_dacs.append(ViewDac(name=v["name"], label=v.get("label"), dac=id_to_dac.get(v.get("dataAccessControl"), ""), mappings=mp,
                                      at_assoc_output=vid in oo.get("associations", {}), at_assoc_model=vid in m.get("associations", {}),
                                      extra={k: val for k, val in v.items() if k not in ("classDefinition", "name", "label", "view", "dataAccessControl", "mappings")}))
    view.warnings.extend(cx.warn)
    return view


def _parse_view_param(cx: _Ctx, pid: str, id_to_name: dict) -> ViewParameter:
    p = cx.c[pid]
    vp = ViewParameter(name=p["name"], label=p.get("label"), dtype=p.get("dataType"), length=p.get("length", 0), precision=p.get("precision", 0),
                       scale=p.get("scale", 0), default=p.get("default"), default_value=p.get("defaultValue"), value=p.get("value"))
    if "valueHelpDefinition" in p:
        r = cx.c.get(p["valueHelpDefinition"], {})
        vp.value_help = {k: v for k, v in r.items() if k != "classDefinition"}
    if "sourceParameter" in p:
        sp = p["sourceParameter"]
        for oid, o in cx.c.items():
            if o["classDefinition"] == CLS + "Entity" and sp in (o.get("parameters") or {}):
                vp.source = (id_to_name.get(oid, o["name"]), cx.c[sp]["name"])
    vp.extra = {k: v for k, v in p.items() if k not in ("classDefinition", "name", "label", "dataType", "length", "precision", "scale", "default", "defaultValue", "value", "valueHelpDefinition", "sourceParameter")}
    return vp


def parse_definition(view: View, cdef: dict) -> None:
    """Definition side: usage, annotations, query. Non-derived remainders -> view.def_extra/elem_extra."""
    from .emitter import derive_definition, usage_of_definition   # late imports (circular)
    view.label = cdef.get("@EndUserText.label", view.label)
    view.external = cdef.get("@DataWarehouse.consumption.external")
    view.comment = cdef.get("@DataWarehouse.comment")
    view.tags = cdef.get("@DataWarehouse.businessDefinition.tags")
    view.dac_usage = cdef.get("@DataWarehouse.dataAccessControl.usage")
    view.query = cdef.get("query")
    view.meta = cdef.get("_meta")
    usage_of_definition(view, cdef)
    # remainder = original minus derived
    derived = derive_definition(view, use_extra=False)
    view.def_extra = {k: v for k, v in cdef.items() if k not in ("elements", "query") and derived.get(k) != v}
    view.def_suppress = [k for k in derived if k not in ("elements", "query") and k not in cdef]
    view.elem_suppress = {}
    for n, de in derived.get("elements", {}).items():
        if n not in oelems_all(cdef):
            view.elem_suppress[n] = None
        else:
            miss = [k for k in de if k not in cdef["elements"][n]]
            if miss:
                view.elem_suppress[n] = miss
    oelems = cdef.get("elements", {})
    delems = derived.get("elements", {})
    view.elem_extra = {}
    for n, e in oelems.items():
        de = delems.get(n, {})
        ex = {k: v for k, v in e.items() if de.get(k) != v}
        if ex or n not in delems:
            view.elem_extra[n] = ex


def oelems_all(cdef):
    return cdef.get("elements", {})


def parse_package(csn: dict) -> Package:
    """Whole CSN file -> Package (all graphical views + remainder)."""
    pkg = Package()
    defs = csn.get("definitions", {})
    eds = csn.get("editorSettings", {})
    for name, entry in eds.items():
        if isinstance(entry, dict) and "uiModel" in entry and name in defs:
            v = parse_ui(name, entry)
            v.name = name
            parse_definition(v, defs[name])
            pkg.views.append(v)
        else:
            pkg.editor_extra[name] = entry
    gv = {v.name for v in pkg.views}
    pkg.defs_extra = {k: v for k, v in defs.items() if k not in gv}
    pkg.top_extra = {k: v for k, v in csn.items() if k not in ("definitions", "editorSettings")}
    return pkg


def parse_file(path: str) -> Package:
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    # Wrapper {_meta, csn}
    if "csn" in d and "definitions" not in d and isinstance(d["csn"], dict):
        d = d["csn"]
    return parse_package(d)
