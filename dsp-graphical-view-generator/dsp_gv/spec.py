"""Declarative spec format (YAML/JSON) -> IR.

A spec describes a view as a pipeline with named inputs (no UUIDs, no manual
successorElement wiring)::

    package: {name: SALES_DEMO, catalog: ["../sources/*.csn.json"]}
    views:
      - view: OrdersEu
        label: "Orders EU"
        usage: relational
        sources: {sf: {object: SOURCE_ORDERS}}
        pipeline:
          - {id: p1, op: project, from: sf, keep: {ORDER_MONTH: ORDER_MONTH, QTY: QTY}}
          - {id: f1, op: filter,  from: p1, where: "ORDER_MONTH = '202411'"}
          - {id: ag, op: aggregate, from: f1, measures: {QTY: SUM}}
        output: {from: ag, keys: []}

Operations: ``project``, ``filter``, ``calc``, ``aggregate``, ``join``, ``union`` (sources = ``sources``).
See README.md for all options and ``specs/`` for examples.
"""
from __future__ import annotations

import copy
import glob
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from . import ir
from .catalog import Catalog, CatalogError, SourceDef
from .ir import (AggregationNode, Association, CalcNode, Column, Context, DacNode, DimensionNode, EntityNode, EntityParam,
                 FilterNode, Hierarchy, JoinNode, ModelInfo, OutputNode, Package, ProjectionNode, SourceInfo, UnionNode,
                 View, ViewDac, ViewParameter)
from . import profiles
from .naming import NamingConfig


class SpecError(ValueError):
    pass


NUMERIC = {"cds.Decimal", "cds.DecimalFloat", "cds.Integer", "cds.Integer64", "cds.Double"}
TYPES = {"string": None, "decimal": "cds.Decimal", "decimalfloat": "cds.DecimalFloat", "integer": "cds.Integer", "integer64": "cds.Integer64",
         "date": "cds.Date", "time": "cds.Time", "timestamp": "cds.Timestamp", "datetime": "cds.DateTime", "boolean": "cds.Boolean",
         "double": "cds.Double", "binary": "cds.Binary"}
DIM_TYPE = {"dimension": "View (Dimension)", "text": "View (Text)", "hierarchy": "View (Hierarchy)", "hierarchy_dir": "View (Hierarchy with Directory)",
            "fact": "View", "fact_legacy": "View", "relational": "View"}
ENTITY_DEFAULT_PROPS = {"isDeltaOutboundOn": False, "isDeletionVector": False, "isOptimizeWrite": False, "isPinToMemoryEnabled": False,
                        "isAllowConsumption": False, "isHiddenInUi": False}
NODE_TITLE = {ir.PROJECTION: "Projection", ir.FILTER: "Filter", ir.CALC: "Calculated Columns", ir.AGGREGATION: "Aggregation",
              ir.JOIN: "Join", ir.UNION: "Union"}
JOIN_TYPES = ("inner", "left", "right", "full")
AGG_FUNCS = ("SUM", "MAX", "MIN", "AVG", "COUNT")
CARDINALITIES = ("*:1", "1:*", "1:1", "*:*")
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def load_spec(path: str) -> dict:
    """JSON or YAML (PyYAML only needed for .yaml/.yml)."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if path.endswith((".yaml", ".yml")):
        try:
            import yaml
        except ImportError as e:  # pragma: no cover
            raise SpecError("PyYAML not installed: 'pip install pyyaml' or write the spec as .json") from e
        try:
            return _fix_keys(yaml.safe_load(text))
        except yaml.YAMLError as e:
            raise SpecError(f"{path}: invalid YAML: {str(e).splitlines()[0] if str(e) else e}") from None
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise SpecError(f"{path}: invalid JSON: {e}") from None


def _fix_keys(o):
    """YAML 1.1 reads the key ``on`` as boolean True; map it back to 'on'."""
    if isinstance(o, dict):
        return {("on" if k is True else "off" if k is False else k): _fix_keys(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_fix_keys(x) for x in o]
    return o


def parse_type(t: str) -> tuple[Optional[str], int, int, int]:
    """'string(8)' | 'decimal(17,3)' | 'integer' -> (dtype, length, precision, scale)"""
    m = re.match(r"^\s*([A-Za-z0-9]+)\s*(?:\(\s*(\d+)\s*(?:,\s*(\d+)\s*)?\))?\s*$", str(t))
    if not m or m[1].lower() not in TYPES:
        raise SpecError(f"unknown data type {t!r} (allowed: {', '.join(TYPES)}; format e.g. string(8), decimal(17,3))")
    k = m[1].lower()
    a, b = int(m[2] or 0), int(m[3] or 0)
    if k == "string":
        return None, a, 0, 0
    if k in ("decimal", "decimalfloat"):
        return TYPES[k], 0, a, b
    return TYPES[k], 0, 0, 0


@dataclass
class BuildResult:
    package: Package
    catalog: Catalog
    naming: NamingConfig
    order: list = field(default_factory=list)     # view names in import order
    deps: dict = field(default_factory=dict)      # view -> {"package": [...], "external": [...]} (same-package / external deps)
    meta: dict = field(default_factory=dict)


def _quote(name: str) -> str:
    return name if _IDENT.match(name) else '"' + name.replace('"', '""') + '"'


class ViewBuilder:
    def __init__(self, vs: dict, cat: Catalog, pkg: dict, naming: NamingConfig):
        if "view" not in vs:
            raise SpecError("view entry without 'view:'")
        self.vs, self.cat, self.pkg, self.naming = vs, cat, pkg, naming
        self.name = vs["view"]
        self.nodes: dict[str, ir.Node] = {}          # spec ID -> node
        self.order: list = []
        self.counts: dict[str, int] = {}
        self.deps_pkg: list[str] = []
        self.deps_ext: list[str] = []
        self.warn: list[str] = []

    def _agg_name(self, where: str, fn: str) -> str:
        """Validate an aggregation function name (case-insensitive)."""
        fn = fn.upper()
        if fn not in AGG_FUNCS:
            raise self.err(f"{where}: aggregation function {fn!r} unknown (allowed: {', '.join(AGG_FUNCS)})")
        return fn

    def err(self, msg: str) -> SpecError:
        return SpecError(f"{self.name}: {msg}")

    # ------------------------------------------------------------------
    def node(self, ref: str) -> ir.Node:
        if ref not in self.nodes:
            raise self.err(f"unknown input {ref!r} (known: {', '.join(self.nodes)})")
        return self.nodes[ref]

    def _title(self, kind: str, given: Optional[str]) -> str:
        if given:
            return given
        self.counts[kind] = self.counts.get(kind, 0) + 1
        return f"{NODE_TITLE[kind]} {self.counts[kind]}"

    def _register(self, sid: str, n: ir.Node) -> ir.Node:
        if sid in self.nodes:
            raise self.err(f"duplicate ID {sid!r}")
        self.nodes[sid] = n
        self.order.append(n)
        return n

    @staticmethod
    def _visible(n: ir.Node) -> list:
        return [(j, c) for j, c in enumerate(n.columns) if not c.removed]

    measures_enabled = True

    def _inherit(self, c: Column, src_kind: str) -> Column:
        """Derive the column for the successor node (without chain pointer)."""
        n = c.clone(succ=None, removed=None, aggregated=None)
        if src_kind == ir.ENTITY:        # association references of the source view only apply at the entity node (as confirmed in a live tenant)
            n.foreign_text = n.foreign_key = n.foreign_hierarchy = None
            n.refs.pop("labelElement", None)
        if src_kind == ir.AGGREGATION:
            if c.aggregated:
                if self.measures_enabled and c.type in NUMERIC and not c.key:
                    n.measure = True
                else:
                    n.measure, n.aggregation = None, None
        # calculated attributes only apply at the originating node (as confirmed in a live tenant)
        if src_kind in (ir.CALC, ir.AGGREGATION, ir.JOIN):
            n.calculated, n.expression = None, None
        return n

    def _finish(self, n: ir.Node) -> None:
        for i, c in enumerate(n.columns):
            c.index_order = i

    def _link(self, pred: ir.Node, mapping: dict[int, int]) -> None:
        for j, jn in mapping.items():
            pred.columns[j].succ = jn

    def _single(self, n: ir.Node, inp: ir.Node, cols_in: list, kind_src: Optional[str] = None) -> None:
        """Take over the input columns (visible ones only) 1:1; sets the chain."""
        mapping = {}
        for k, (j, c) in enumerate(cols_in):
            n.columns.append(self._inherit(c, inp.kind))
            mapping[j] = k
        self._link(inp, mapping)

    # ---- Sources ----
    def _resolve_space(self, sid: str, obj: str, space: Optional[str]) -> Optional[str]:
        """Check the project-wide object -> space mapping (``_spaces.yaml`` / ``package.spaces``) against ``space:``.

        If ``obj`` is mapped to a different space than the package and ``space:`` is missing, it is set (note);
        if an explicit ``space:`` contradicts the mapping, that is an error (confirmed in a live tenant: a source
        without space prefix -> 'cannot be saved because it depends on following missing objects').
        """
        mapped = (self.pkg.get("_spaces") or {}).get(obj)
        if mapped is None:
            return space
        if space is None:
            if mapped == self.pkg.get("space"):
                return None
            self.warn.append(f"{sid}: source {obj} is mapped to {mapped} (package: {self.pkg.get('space')}); space: {mapped} set automatically")
            return mapped
        if space != mapped:
            raise self.err(f"source {obj}: space {space!r} contradicts the mapping ({mapped!r}, _spaces.yaml)")
        return space

    def add_source(self, sid: str, s: dict) -> None:
        obj = s.get("object") or sid
        space = self._resolve_space(sid, obj, s.get("space"))
        if "csn" in s:
            for p in glob.glob(os.path.join(self.pkg.get("_base", "."), s["csn"])):
                self.cat.add_csn(p)
        ov = {k: s.get(k) for k in ("type_code", "category", "modification_date", "deployment_date", "label", "object_status")}
        if "type" in s:
            ov["type_code"] = s["type"]
        if "mod" in s:
            ov["modification_date"] = s["mod"]
        if "dep" in s:
            ov["deployment_date"] = s["dep"]
        if "status" in s:
            ov["object_status"] = str(s["status"])
        try:
            sd = self.cat.source(obj, **ov)
        except CatalogError as e:
            raise self.err(str(e)) from None
        if obj in self.cat.views:
            self.deps_pkg.append(obj)
        else:
            self.deps_ext.append(obj)
        cols = sd.entity_columns()
        if "columns" in s:                                   # subset/order of the source columns
            by = {c.new_name: c for c in cols}
            miss = [c for c in s["columns"] if c not in by]
            if miss:
                raise self.err(f"source {obj}: columns {miss} unknown (present: {list(by)[:15]})")
            cols = [by[c] for c in s["columns"]]
        for over_col, over in (s.get("overrides") or {}).items():
            c = next((x for x in cols if x.new_name == over_col), None)
            if c is None:
                raise self.err(f"source {obj}: override for unknown column {over_col!r}")
            for k, v in over.items():
                setattr(c, k, v)
        props = dict(ENTITY_DEFAULT_PROPS)
        props.update(sd.props)
        props.update(s.get("props") or {})
        name = f"{space}.{obj}" if space else obj
        if space:
            props.setdefault("alias", f"{obj}(1)")
        si = SourceInfo(label=s.get("label", sd.label), type_code=sd.type_code, category=sd.category, modification_date=sd.modification_date,
                        deployment_date=sd.deployment_date, object_status=sd.object_status, props=props)
        if space:
            self.ctx = getattr(self, "ctx", [])
            if space not in [c.name for c in self.ctx]:
                self.ctx.append(Context(name=space, label=space, space=space, schema=space))
            si.context = space
        if si.category is None:
            si.category = None
        for i, c in enumerate(cols):
            c.index_order = i
        en = EntityNode(name=sid, orig_name=(name if name != sid else None), columns=cols, src=si)
        if sd.hierarchies and sd.type_code == 4:
            si.hierarchies = copy.deepcopy(sd.hierarchies)
        self._register(sid, en)

    # ---- Operations ----
    def op_project(self, sid: str, o: dict) -> None:
        inp = self.node(o["from"])
        vis = self._visible(inp)
        names = [c.new_name for _, c in vis]

        def need(cols, what):
            miss = [c for c in cols if c not in names]
            if miss:
                raise self.err(f"{sid}: {what} {miss} not in {o['from']} (columns: {names[:20]})")
        keep, rename, drop = o.get("keep"), dict(o.get("rename") or {}), o.get("drop")
        prefix, suffix = o.get("prefix", ""), o.get("suffix", "")
        if isinstance(keep, dict):
            need(keep, "keep")
            rename.update(keep)
            keepset = list(keep)
        elif keep is not None:
            need(keep, "keep")
            keepset = list(keep)
        else:
            keepset = list(names)
        if drop:
            need(drop, "drop")
            keepset = [k for k in keepset if k not in drop]
        need(rename, "rename")
        n = ProjectionNode(name=self._title(ir.PROJECTION, o.get("name")), inputs=[inp.name], extra={"_isProjectionNode": False})
        mapping, k = {}, 0
        for j, c in vis:
            nc = self._inherit(c, inp.kind)
            if c.new_name in keepset:
                nc.new_name = rename.get(c.new_name, prefix + c.new_name + suffix if (prefix or suffix) else c.new_name)
                mapping[j] = k
                k += 1
            else:
                nc.removed = True
            n.columns.append(nc)
        # duplicate names after renaming?
        live = [c.new_name for c in n.columns if not c.removed]
        dup = {x for x in live if live.count(x) > 1}
        if dup:
            raise self.err(f"{sid}: duplicate column names after renaming {sorted(dup)}")
        # note: input columns dropped by the back-reference (refs) are cleaned up
        self._fix_refs(n)
        if o.get("order"):
            self.warn.append(f"{sid}: 'order' is not supported (order = input order)")
        # chaining: every visible input element -> projection element (also for removed columns)
        for pos, (j, c) in enumerate(vis):
            inp.columns[j].succ = pos
        # projection columns -> successors are linked at the next node (only non-removed ones)
        self._finish(n)
        self._register(sid, n)

    def _fix_refs(self, n: ir.Node) -> None:
        names = {c.new_name for c in n.columns if not c.removed}
        for c in n.columns:
            for p, r in list(c.refs.items()):
                if r not in names:
                    del c.refs[p]

    def op_filter(self, sid: str, o: dict) -> None:
        inp = self.node(o["from"])
        n = FilterNode(name=self._title(ir.FILTER, o.get("name")), inputs=[inp.name], condition=o["where"].strip() if isinstance(o["where"], str) else o["where"])
        self._single(n, inp, self._visible(inp))
        self._finish(n)
        self._register(sid, n)

    def op_calc(self, sid: str, o: dict) -> None:
        inp = self.node(o["from"])
        n = CalcNode(name=self._title(ir.CALC, o.get("name")), inputs=[inp.name])
        self._single(n, inp, self._visible(inp))
        for c in n.columns:
            c.calculated = True
            c.expression = _quote(c.new_name)
        for a in o.get("add", []):
            dt, ln, pr, sc = parse_type(a.get("type", "string(40)"))
            c = Column(name=a["name"], new_name=a["name"], label=a.get("label", a["name"]), dtype=dt, length=ln, precision=pr, scale=sc,
                       calculated=True, expression=a["expr"].strip())
            if a.get("measure"):
                c.measure, c.aggregation = True, self._agg_name(sid, a["measure"] if isinstance(a["measure"], str) else "SUM")
            if a.get("key"):
                c.key = c.not_null = True
            for k in ("semantic",):
                if k in a:
                    setattr(c, k, a[k])
            if any(x.new_name == c.new_name for x in n.columns):
                raise self.err(f"{sid}: calculated column {c.new_name!r} already exists")
            n.columns.append(c)
        self._finish(n)
        self._register(sid, n)

    def op_aggregate(self, sid: str, o: dict) -> None:
        inp = self.node(o["from"])
        having = (o.get("having") or "").strip()
        n = AggregationNode(name=self._title(ir.AGGREGATION, o.get("name")), inputs=[inp.name])
        self._single(n, inp, self._visible(inp))
        meas = o.get("measures") or {}
        by = {c.new_name: c for c in n.columns}
        for col, f in meas.items():
            if col not in by:
                raise self.err(f"{sid}: measure {col!r} not in {o['from']}")
            by[col].aggregated = True
            fn = (f["func"] if isinstance(f, dict) else f).upper()
            if fn not in AGG_FUNCS:
                raise self.err(f"{sid}: aggregation function {fn!r} unknown (allowed: {', '.join(AGG_FUNCS)})")
            if fn not in ("SUM", "MAX"):
                self.warn.append(f"{sid}: aggregation {fn} on {col} was never confirmed in a tenant (untested; SUM and MAX are)")
            by[col].aggregation = fn
        for col, t in (o.get("types") or {}).items():
            if col not in by:
                raise self.err(f"{sid}: types {col!r} not in {o['from']}")
            by[col].dtype, by[col].length, by[col].precision, by[col].scale = parse_type(t)
        for c in n.columns:
            c.calculated = True
        self._finish(n)
        if not having:
            self._register(sid, n)
            return
        # HAVING on the aggregation node: DSP rejects it at deploy ('invalid SQL') -> filter node AFTER the aggregation.
        # successors pointing at ``sid`` see the filter afterwards (same pattern as confirmed: aggregation -> filter).
        self._register(f"{sid}__agg", n)
        f = FilterNode(name=self._title(ir.FILTER, None), inputs=[n.name], condition=having)
        self._single(f, n, self._visible(n))
        self._finish(f)
        self._register(sid, f)
        self.warn.append(f"{sid}: 'having' on the aggregation node converted into filter node {f.name!r} (DSP: HAVING -> invalid SQL)")

    def op_join(self, sid: str, o: dict) -> None:
        l, r = self.node(o["left"]), self.node(o["right"])
        n = ir.JoinNode(name=self._title(ir.JOIN, o.get("name")), inputs=[l.name, r.name])
        t = o.get("type", "inner")
        if t not in JOIN_TYPES:
            raise self.err(f"{sid}: join type {t!r} unknown (allowed: {', '.join(JOIN_TYPES)})")
        if t in ("right", "full"):
            self.warn.append(f"{sid}: join type {t!r} was never observed in real exports (untested, may be rejected by DSP)")
        n.join_type = None if t == "inner" else t
        card = o.get("cardinality")
        if card:
            if str(card) not in CARDINALITIES:
                raise self.err(f"{sid}: cardinality {card!r} unknown (allowed: {', '.join(CARDINALITIES)})")
            if str(card) != "*:1":
                self.warn.append(f"{sid}: cardinality {card} was never observed in real exports (untested; only *:1 is)")
            a, b = str(card).split(":")
            n.left_cardinality, n.right_cardinality = a, b
        lv, rv = self._visible(l), self._visible(r)
        mapl = {}
        for k, (j, c) in enumerate(lv):
            n.columns.append(self._inherit(c, l.kind))
            mapl[j] = k
        mapr = {}
        for k, (j, c) in enumerate(rv):
            n.columns.append(self._inherit(c, r.kind))
            mapr[j] = len(lv) + k
        self._link(l, mapl)
        self._link(r, mapr)
        for pair in o["on"]:
            lc, rc = pair
            try:
                li, ri = l.index(lc), r.index(rc)
            except KeyError as e:
                raise self.err(f"{sid}: join condition {pair}: {e.args[0]}") from None
            if l.columns[li].removed or r.columns[ri].removed:
                raise self.err(f"{sid}: join column {pair} is removed in the projection")
            n.mappings.append((li, ri))
        self._finish(n)
        self._register(sid, n)

    def op_union(self, sid: str, o: dict) -> None:
        ins = [self.node(i) for i in o["inputs"]]
        mode, by0 = o.get("mode", "all"), o.get("by", "name")
        if mode not in ("all", "distinct"):
            raise self.err(f"{sid}: union mode {mode!r} unknown (allowed: all, distinct)")
        if by0 not in ("name", "position"):
            raise self.err(f"{sid}: union by {by0!r} unknown (allowed: name, position)")
        if mode == "distinct":
            self.warn.append(f"{sid}: union distinct was never observed in real exports (untested)")
        n = ir.UnionNode(name=self._title(ir.UNION, o.get("name")), inputs=[i.name for i in ins], union_all=(mode == "all"))
        mapcols = o.get("columns")      # optional: [{name, from: {input_id: column}}]
        by = o.get("by", "name")
        if mapcols:
            for k, mc in enumerate(mapcols):
                base = None
                for iid, i in zip(o["inputs"], ins):
                    cname = (mc.get("from") or {}).get(iid)
                    if cname is None:
                        continue
                    try:
                        c = i.col(cname)
                    except KeyError as e:
                        raise self.err(f"{sid}: {e.args[0]}") from None
                    if base is None:
                        base = self._inherit(c, i.kind)
                        base.new_name = mc["name"]
                        n.columns.append(base)
                    c.succ = len(n.columns) - 1
                if base is None:
                    raise self.err(f"{sid}: union column {mc['name']!r} has no source")
        elif by == "position":
            widths = {len(self._visible(i)) for i in ins}
            if len(widths) != 1:
                raise self.err(f"{sid}: union by position needs the same column count, has {sorted(widths)}")
            first = self._visible(ins[0])
            for k, (j, c) in enumerate(first):
                n.columns.append(self._inherit(c, ins[0].kind))
            for i in ins:
                for k, (j, c) in enumerate(self._visible(i)):
                    i.columns[j].succ = k
        else:
            names: list[str] = []
            for i in ins:
                for _, c in self._visible(i):
                    if c.new_name not in names:
                        names.append(c.new_name)
            first_of = {}
            for nm in names:
                for i in ins:
                    hit = [c for _, c in self._visible(i) if c.new_name == nm]
                    if hit:
                        first_of[nm] = (i, hit[0])
                        break
            for nm in names:
                i, c = first_of[nm]
                n.columns.append(self._inherit(c, i.kind))
            for i in ins:
                for j, c in self._visible(i):
                    c.succ = names.index(c.new_name)
        # key only if every supplying input column is a key (as observed in DSP exports of unions)
        for jc, uc in enumerate(n.columns):
            srcs = [c for i in ins for c in i.columns if c.succ == jc]
            if uc.key and not all(c.key for c in srcs):
                uc.key = None
                uc.not_null = None
        self._finish(n)
        self._register(sid, n)

    # ---- Output ----
    def build_output(self, o: dict, usage: str) -> OutputNode:
        inp = self.node(o["from"]) if "from" in o else self.order[-1]
        out = OutputNode(name=self.name, inputs=[inp.name])
        vis = self._visible(inp)
        if o.get("order"):
            pos = {n: i for i, n in enumerate(o["order"])}
            unknown = [n for n in o["order"] if n not in [c.new_name for _, c in vis]]
            if unknown:
                raise self.err(f"output.order: columns {unknown} not present")
            vis = sorted(vis, key=lambda t: pos.get(t[1].new_name, len(pos)))
        self._single(out, inp, vis)
        cols = out.columns
        names = [c.new_name for c in cols]

        def need(lst, what):
            miss = [x for x in lst if x not in names]
            if miss:
                raise self.err(f"output.{what}: columns {miss} not present (columns: {names[:25]})")
        # keys: only what the spec names (otherwise source keys pass through joins/unions and yield partial keys)
        if "keys" not in o:
            for c in cols:
                c.key = c.not_null = None
        if "keys" in o:
            need(o["keys"], "keys")
            for c in cols:
                if c.new_name in o["keys"]:
                    c.key = c.not_null = True
                else:
                    c.key = None
            if len(o["keys"]) > 1 and "compound_key" not in o:
                out.compound_key = list(o["keys"])
        if "compound_key" in o:
            need(o["compound_key"], "compound_key")
            out.compound_key = list(o["compound_key"])
        if o.get("representative_key"):
            need([o["representative_key"]], "representative_key")
            out.representative_key = o["representative_key"]
        # usage semantics
        dims = o.get("dimensions", usage == "dimension")      # corpus: text/hierarchy/fact attributes usually without isDimension
        for c in cols:
            c.dimension = True if (dims and not c.measure) else None
        # column overrides
        for cn, ov in (o.get("columns") or {}).items():
            need([cn], "columns")
            c = next(x for x in cols if x.new_name == cn)
            for k, v in ov.items():
                if k == "type":
                    c.dtype, c.length, c.precision, c.scale = parse_type(v)
                elif k == "measure":
                    c.measure, c.aggregation = (True, self._agg_name(cn, v if isinstance(v, str) else (c.aggregation or "SUM"))) if v else (None, None)
                    if v:
                        c.dimension = None
                elif k == "key":
                    c.key = c.not_null = True if v else None
                elif k in ("label", "semantic", "dimension", "visible", "not_null"):
                    setattr(c, k, v)
                elif k == "unit":
                    need([v], "columns.unit")
                    c.refs["unitTypeElement"] = v
                elif k == "label_element":
                    need([v], "columns.label_element")
                    c.refs["labelElement"] = v
                else:
                    raise self.err(f"output.columns.{cn}: option {k!r} unknown")
        for kcol, tcol in (o.get("labels") or {}).items():          # key -> text column (labelElement)
            need([kcol, tcol], "labels")
            next(x for x in cols if x.new_name == kcol).refs["labelElement"] = tcol
        # hierarchies
        for h in o.get("hierarchies") or []:
            need([h["parent"], h["child"]], "hierarchies")
            out.hierarchies.append(Hierarchy(kind="parent_child", name=h["name"], label=h.get("label", h["name"]), parent=h["parent"], child=h["child"]))
        if o.get("hierarchy_with_directory"):
            out.hierarchy_with_directory = o["hierarchy_with_directory"]
        # parameters
        for p in o.get("parameters") or []:
            dt, ln, pr, sc = parse_type(p.get("type", "string(40)"))
            dv = p.get("default")
            out.parameters.append(ViewParameter(name=p["name"], label=p.get("label"), dtype=dt, length=ln, precision=pr, scale=sc,
                                                default="" if dv is not None else None, default_value=dv, value=dv,
                                                value_help=p.get("value_help")))
        if o.get("native_types", self.vs.get("native_types", True)):
            # DSP also writes nativeDataType on output elements of local chains (as in an exported view); confirmed in a live tenant
            nat = {None: "NVARCHAR", "cds.Decimal": "DECIMAL", "cds.Integer": "INTEGER", "cds.Date": "DATE"}
            for c in cols:
                if c.native_type is None and c.dtype in nat:
                    c.native_type = nat[c.dtype]
        for i, c in enumerate(cols):
            c.index_order = i
            c.succ = None
        return out

    def add_associations(self, view: View, items: list) -> None:
        out = view.output
        names = [c.new_name for c in out.columns]
        for a in items:
            tname = a["target"]
            if tname in self.cat.views:
                self.deps_pkg.append(tname)
            else:
                self.deps_ext.append(tname)
            try:
                sd = self.cat.source(tname)
            except CatalogError as e:
                raise self.err(f"association {a.get('name')}: {e}") from None
            kind = a.get("kind", "dimension")
            aname = a["name"]
            tcols = [c.clone(succ=None, refs=dict(c.refs)) for c in sd.columns]
            for i, c in enumerate(tcols):
                c.index_order = i
            tnames = [c.new_name for c in tcols]
            maps = []
            for oc, tc in a["on"].items():
                if oc not in names:
                    raise self.err(f"Association {aname}: output column {oc!r} unknown")
                if tc not in tnames:
                    raise self.err(f"Association {aname}: column {tc!r} not in {tname} (columns: {tnames[:15]})")
                maps.append((names.index(oc), tnames.index(tc)))
                col = out.columns[names.index(oc)]
                if kind == "text":
                    col.foreign_text = aname
                elif kind == "hierarchy":
                    col.foreign_hierarchy = aname
                else:
                    col.foreign_key = aname
            dtype = a.get("target_type") or ("Local Table" if sd.kind == "table" else DIM_TYPE.get(sd.usage, "View"))
            src = SourceInfo(label=a.get("target_label", sd.label), type_code=dtype, category=sd.category, modification_date=sd.modification_date,
                             deployment_date=sd.deployment_date, object_status=sd.object_status,
                             props={"isDeltaOutboundOn": False, "isPinToMemoryEnabled": False, "isAllowConsumption": False})
            if sd.hierarchies:
                src.hierarchies = copy.deepcopy(sd.hierarchies)
            view.dim_nodes.append(DimensionNode(name=tname, columns=tcols, src=src))
            view.associations.append(Association(name=aname, label=a.get("label", f"{self.name} to {tname}"), target=tname, mappings=maps))

    # ---- Overall ----
    def build(self) -> View:
        vs = self.vs
        usage = vs.get("usage", "relational")
        if usage not in ir.USAGES:
            raise self.err(f"unknown usage {usage!r} (allowed: {', '.join(ir.USAGES)})")
        self.measures_enabled = usage in ("fact", "fact_legacy")
        srcs = vs.get("sources") or {}
        objs = [(s or {}).get("object") or sid for sid, s in srcs.items()]
        seen: dict[str, int] = {}
        for sid, s in srcs.items():
            s = dict(s or {})
            obj = s.get("object") or sid
            if objs.count(obj) > 1:                      # source used more than once: alias <Name>(n) as in the editor
                seen[obj] = seen.get(obj, 0) + 1
                s.setdefault("props", {})["alias"] = f"{obj}({seen[obj]})"
            self.add_source(sid, s)
        ops = {"project": self.op_project, "filter": self.op_filter, "calc": self.op_calc, "aggregate": self.op_aggregate,
               "join": self.op_join, "union": self.op_union}
        for st in vs.get("pipeline") or []:
            sid = st.get("id")
            if not sid:
                raise self.err("pipeline step without 'id'")
            op = st.get("op")
            if op not in ops:
                raise self.err(f"{sid}: unknown op {op!r} (allowed: {', '.join(ops)})")
            try:
                ops[op](sid, st)
            except KeyError as e:
                raise self.err(f"{sid}: required key {e.args[0]!r} missing") from None
        o = vs.get("output") or {}
        out = self.build_output(o, usage)
        nodes = list(self.order) + [out]
        label = vs.get("label", self.name)
        external = vs.get("external")
        sfx = self.naming.exposed_suffix
        if external is None:
            external = bool(sfx and self.name.endswith(sfx))
        cat = {"relational": None, "dimension": "DIMENSION", "fact": "SQLFACT", "fact_legacy": "FACT", "text": "TEXT",
               "hierarchy": "HIERARCHY", "hierarchy_dir": "HIERARCHY_WITH_DIRECTORY"}[usage]
        out.category = cat
        out.modification_date, out.deployment_date, out.object_status = 0, 0, "0"
        out.props = {"type": "graphicView", "isDeltaOutboundOn": False, "isDeletionVector": False, "isOptimizeWrite": False, "isPinToMemoryEnabled": False}
        if not external:
            out.props["isAllowConsumption"] = False
        view = View(name=self.name, label=label, usage=usage, nodes=nodes, external=external)
        view.model = ModelInfo(modification_date=0, deployment_date=0, object_status="0")
        view.contexts = getattr(self, "ctx", [])
        self.add_associations(view, o.get("associations") or [])
        for d in o.get("dac") or []:
            self.add_dac(view, d)
        desc = vs.get("description")
        hdr = self.pkg.get("comment_header")
        if vs.get("comment"):
            view.comment = vs["comment"]
        elif desc and hdr:
            view.comment = hdr.format(description=desc)
        elif desc:
            view.comment = f"/* Description: {desc} */"
        if vs.get("tags"):
            view.tags = [{"key": t, "text": t} for t in vs["tags"]]
        view.meta = {"dependencies": {"folderAssignment": vs.get("folder")}}
        from .layout import layout
        layout(view)
        return view

    def add_dac(self, view: View, d: dict) -> None:
        out = view.output
        names = [c.new_name for c in out.columns]
        cols = []
        for i, cn in enumerate(d["columns"]):
            cols.append(Column(name=cn["name"], new_name=cn["name"], label=cn.get("label", cn["name"]), length=cn.get("length", 0),
                               precision=0, scale=0, index_order=i, plain=True, class_def="sap.cdw.commonmodel.Element",
                               ai={"isMeasureBeforeAI": False, "isMeasureAI": False, "isKeyBeforeAI": False, "isKeyAI": False}))
        view.dacs.append(DacNode(name=d["name"], label=d.get("label", d["name"]), columns=cols,
                                 props={"#objectStatus": 0, "businessDefinitionContact": "", "deploymentDate": 0, "isPinToMemoryEnabled": False,
                                        "modificationDate": 0, "principalElementName": d["principal"], "sourceEntityName": d["source_entity"]}))
        mp = []
        cnames = [c.new_name for c in cols]
        for oc, dc in d["on"].items():
            mp.append((names.index(oc), cnames.index(dc)))
        view.view_dacs.append(ViewDac(name=d["name"], dac=d["name"], mappings=mp, at_assoc_output=d.get("at_assoc_output", True)))
        # definition level (example: live:<SPACE>/<VIEW>): usage[{on:[{ref:[column]},"=",{ref:[DAC,criterion]}],target:DAC}]
        usage = view.dac_usage or []
        for oc, dc in d["on"].items():
            usage.append({"on": [{"ref": [oc]}, "=", {"ref": [d["name"], dc]}], "target": d["name"]})
        view.dac_usage = usage


def dac_object_csn(d: dict) -> dict:
    """CSN of the DAC object: ``@DataWarehouse.dataAccessControl.definition{principalElement, sourceEntity}`` + criteria elements.
    UNTESTED: there is only a description of the format (docs/uimodel-format.md 3.12), no raw export of a DAC object."""
    definition = {"principalElement": d["principal"], "sourceEntity": d["source_entity"]}
    if d.get("source_node_element"):
        definition["sourceNodeElement"] = d["source_node_element"]
    if d.get("hierarchy_entity"):
        definition["hierarchyEntity"] = {"=": d["hierarchy_entity"]}
    els = {}
    for c in d["criteria"]:
        els[c["name"]] = {"@EndUserText.label": c.get("label", c["name"]), "type": "cds.String", "length": c.get("length", 8)}
    return {"kind": "entity", "@EndUserText.label": d.get("label", d["name"]),
            "@DataWarehouse.businessDefinition.contact": d.get("contact", ""),
            "@DataWarehouse.dataAccessControl.definition": definition, "elements": els,
            "_meta": {"dependencies": {"folderAssignment": None}}}


def build_spec(spec: dict, base_dir: str = ".", catalog: Optional[Catalog] = None, profile: Optional[str] = None) -> BuildResult:
    if not isinstance(spec, dict):
        raise SpecError("spec must be a mapping with 'package' and 'views'")
    if not isinstance(spec.get("package") or {}, dict):
        raise SpecError("'package' must be a mapping")
    views = spec.get("views") or []
    if not isinstance(views, list) or not all(isinstance(v, dict) for v in views):
        raise SpecError("'views' must be a list of mappings (each with 'view:')")
    names = [v.get("view") for v in views]
    dup = sorted({n for n in names if names.count(n) > 1})
    if dup:
        raise SpecError(f"duplicate view names {dup}")
    pkgspec = dict(spec.get("package") or {})
    pkgspec["_base"] = base_dir
    cat = catalog or Catalog()
    for u in pkgspec.get("uses") or []:                  # build earlier packages so their views are known as sources
        upath = os.path.join(base_dir, u)
        build_spec(load_spec(upath), os.path.dirname(os.path.abspath(upath)), cat, profile)
    for pat in pkgspec.get("catalog") or []:
        pat = os.path.join(base_dir, pat)
        if cat.add_glob(pat) == 0:
            raise SpecError(f"catalog: {pat!r} matches no file")
    naming = profiles.resolve_package(pkgspec, base_dir, profile)
    spaces = dict(pkgspec.get("spaces") or {})          # object -> space, project-wide (file _spaces.yaml in the spec folder)
    sp_file = os.path.join(base_dir, "_spaces.yaml")
    if os.path.isfile(sp_file):
        for k, v in (load_spec(sp_file) or {}).items():
            spaces.setdefault(k, v)
    pkgspec["_spaces"] = spaces
    for name, ts in (pkgspec.get("timestamps") or {}).items():       # explicit timestamps per source
        m = cat.meta.setdefault(name, {})
        m.update({"mod": ts.get("mod", 0), "dep": ts.get("dep", 0), "status": ts.get("status", "1")})
    pkg = Package()
    res = BuildResult(package=pkg, catalog=cat, naming=naming, meta=pkgspec)
    for vs in spec.get("views") or []:
        if vs["view"] in cat.views and pkgspec.get("uses"):
            pass
        vb = ViewBuilder(vs, cat, pkgspec, naming)
        v = vb.build()
        cat.add_view(v)
        pkg.views.append(v)
        res.deps[v.name] = {"package": sorted(set(vb.deps_pkg)), "external": sorted(set(vb.deps_ext))}
        for w in vb.warn:
            v.warnings.append(w)
    # import order (topological by package dependencies, stable)
    done: list[str] = []
    todo = [v.name for v in pkg.views]
    while todo:
        prog = False
        for n in list(todo):
            if all(d in done or d not in todo for d in res.deps[n]["package"]):
                done.append(n)
                todo.remove(n)
                prog = True
        if not prog:
            raise SpecError(f"cyclic dependency between {todo}")
    res.order = done
    for d in spec.get("dac_objects") or []:               # standalone DAC object (no uiModel), shape per docs/uimodel-format.md 3.12
        pkg.defs_extra[d["name"]] = dac_object_csn(d)
    for c in {c.name: c for v in pkg.views for c in v.contexts}.values():
        pkg.defs_extra[c.name] = {"kind": "context", "@DataWarehouse.space.schema": c.schema, "@DataWarehouse.space.name": c.space,
                                  "_meta": {"dependencies": {"folderAssignment": None}}}
    return res


def build_file(path: str, profile: Optional[str] = None) -> BuildResult:
    """Build a spec file; ``profile`` is the default profile used when the spec names none (CLI ``--profile``)."""
    spec = load_spec(path)
    return build_spec(spec, os.path.dirname(os.path.abspath(path)), profile=profile)
