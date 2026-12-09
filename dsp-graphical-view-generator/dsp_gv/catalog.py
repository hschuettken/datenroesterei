"""Source catalog: columns, labels, type code, category and timestamps of the source objects.

Sources are not invented but read from real CSN exports::

    cat = Catalog()
    cat.add_csn("csn/sources/<export>.csn.json")      # definitions[...] -> sources; uiModel entities -> timestamps
    src = cat.source("SOURCE_TABLE")

Timestamps (modificationDate/deploymentDate) only appear in uiModel entity nodes of other views; ``add_csn``
collects them from every uiModel (preferring non-zero values). If they are missing they stay 0 and the
validator warns that the source has changed.
"""
from __future__ import annotations

import copy
import glob
import json
import os
from dataclasses import dataclass, field
from typing import Optional

from . import ir
from .ir import Column, View

PATTERN_CATEGORY = {"ANALYTICAL_DIMENSION": "DIMENSION", "LANGUAGE_DEPENDENT_TEXT": "TEXT",
                    "PARENT_CHILD_HIERARCHY_NODE_PROVIDER": "HIERARCHY", "ANALYTICAL_FACT": "SQLFACT", "DATA_STRUCTURE": None}
CDS_PLAIN = {"cds.String"}


class CatalogError(KeyError):
    pass


@dataclass
class SourceDef:
    name: str
    label: str = ""
    kind: str = "table"                 # table | view
    type_code: Optional[int] = 9
    category: Optional[str] = None
    columns: list = field(default_factory=list)
    modification_date: int = 0
    deployment_date: int = 0
    object_status: str = "1"
    props: dict = field(default_factory=dict)
    hierarchies: list = field(default_factory=list)
    usage: str = "relational"
    origin: str = ""                    # file name

    def entity_columns(self) -> list:
        return [c.clone(succ=None) for c in self.columns]


def column_from_csn(name: str, el: dict, remote: bool = False) -> Column:
    """CSN element (definition of a table/view) -> Column, as an entity node holds it."""
    t = el.get("type", "cds.String")
    c = Column(name=name, new_name=name, label=el.get("@EndUserText.label", name),
               dtype=None if t in CDS_PLAIN else t, length=el.get("length", 0) or 0, precision=el.get("precision", 0) or 0, scale=el.get("scale", 0) or 0)
    if el.get("key"):
        c.key = True
    if el.get("notNull"):
        c.not_null = True
    if el.get("@Analytics.dimension"):
        c.dimension = True
    if "@AnalyticsDetails.measureType" in el:
        c.measure = True
        c.aggregation = (el.get("@Aggregation.default") or {}).get("#")
    if "@ObjectModel.text.association" in el:
        c.foreign_text = el["@ObjectModel.text.association"].get("=")
    if "@ObjectModel.foreignKey.association" in el:
        c.foreign_key = el["@ObjectModel.foreignKey.association"].get("=")
    if "@ObjectModel.hierarchy.association" in el:
        c.foreign_hierarchy = el["@ObjectModel.hierarchy.association"].get("=")
    if "@ObjectModel.text.element" in el:
        c.refs["labelElement"] = el["@ObjectModel.text.element"][0]["="]
    if el.get("@Analytics.hidden"):
        c.visible = False
    for k, v in el.items():
        if k.startswith("@Semantics.") and v:
            c.semantic = k
            if isinstance(v, dict) and "=" in v:
                c.refs["unitTypeElement"] = v["="]
    if remote:
        if "@DataWarehouse.native.dataType" in el:
            c.native_type = el["@DataWarehouse.native.dataType"]
        if "@DataWarehouse.capabilities.filter.allowedExpressions" in el:
            c.allowed_expressions = el["@DataWarehouse.capabilities.filter.allowedExpressions"]
    return c


def _scan_entities(csn: dict) -> dict:
    out: dict[str, dict] = {}
    for name, e in (csn.get("editorSettings") or {}).items():
        if not isinstance(e, dict) or "uiModel" not in e:
            continue
        ui = json.loads(e["uiModel"]) if isinstance(e["uiModel"], str) else e["uiModel"]
        c = ui["contents"]
        for o in c.values():
            if o["classDefinition"].endswith(".Entity"):
                out.setdefault(o["name"], []).append(o)
        # the view itself: model/output time stamps
        for o in c.values():
            if o["classDefinition"].endswith(".Output"):
                out.setdefault("__self__" + o["name"], []).append(o)
    return out


class Catalog:
    def __init__(self) -> None:
        self.defs: dict[str, tuple[dict, str, dict]] = {}   # name -> (definition, file, context definitions)
        self.meta: dict[str, dict] = {}                       # name -> {type, category, mod, dep, status}
        self.views: dict[str, View] = {}                      # views built within the package
        self.files: list[str] = []
        self.skipped: list[tuple[str, str]] = []              # (file, reason): matched by a glob but not readable as JSON

    # --- Loading ---
    def add_csn(self, path: str) -> None:
        with open(path, encoding="utf-8") as f:
            csn = json.load(f)
        if "csn" in csn and "definitions" not in csn and isinstance(csn["csn"], dict):
            csn = csn["csn"]
        self.add_dict(csn, os.path.basename(path))

    def add_glob(self, pattern: str) -> int:
        n = 0
        for p in sorted(glob.glob(pattern, recursive=True)):
            if os.path.isfile(p):
                try:
                    self.add_csn(p)
                    n += 1
                except (json.JSONDecodeError, UnicodeDecodeError) as e:
                    self.skipped.append((p, f"{type(e).__name__}: {e}"))
                    continue
        return n

    def add_dict(self, csn: dict, origin: str = "") -> None:
        self.files.append(origin)
        for name, d in (csn.get("definitions") or {}).items():
            if d.get("kind") == "entity" and "elements" in d:
                self.defs.setdefault(name, (d, origin, csn.get("definitions", {})))
        ents = _scan_entities(csn)
        for name, objs in ents.items():
            if name.startswith("__self__"):
                nm = name[len("__self__"):]
                o = objs[0]
                m = self.meta.setdefault(nm, {})
                if o.get("modificationDate") and not m.get("mod"):
                    m.setdefault("self_mod", o.get("modificationDate"))
                    m.setdefault("self_dep", o.get("deploymentDate", 0))
                continue
            m = self.meta.setdefault(name, {})
            for o in objs:
                if "type" in o and "type" not in m:
                    m["type"] = o["type"]
                if o.get("dataCategory") and "category" not in m:
                    m["category"] = o["dataCategory"]
                if o.get("modificationDate") and o["modificationDate"] > m.get("mod", 0):
                    m["mod"] = o["modificationDate"]
                    m["dep"] = o.get("deploymentDate", 0)
                    m["status"] = o.get("#objectStatus", "1")
                for k in ("localSchema", "alias", "contentOwner", "remote"):
                    if k in o and k not in m.setdefault("props", {}):
                        m["props"][k] = o[k]

    def add_view(self, view: View) -> None:
        """View built within the package, used as a source for later views."""
        self.views[view.name] = view

    # --- Access ---
    def has(self, name: str) -> bool:
        return name in self.views or name in self.defs

    def source(self, name: str, **ov) -> SourceDef:
        """Returns the source definition; ``ov`` overrides type_code, category, modification_date, deployment_date, label, props, status."""
        if name in self.views:
            v = self.views[name]
            sd = SourceDef(name=name, label=v.label, kind="view", type_code=3, category=v.output.category,
                           columns=[c.clone(succ=None, index_order=i, refs=dict(c.refs), removed=None, aggregated=None, calculated=None, expression=None, name=c.new_name)
                                    for i, c in enumerate(v.output.columns)], usage=v.usage, origin="package",
                           hierarchies=copy.deepcopy(v.output.hierarchies))
            for c in sd.columns:                  # local views as source: no nativeDataType/allowedExpressions (case 3)
                c.native_type, c.allowed_expressions, c.filter_enabled = None, None, None
            m = self.meta.get(name, {})
            sd.modification_date, sd.deployment_date = m.get("mod", 0), m.get("dep", 0)
        elif name in self.defs:
            d, origin, _ctx = self.defs[name]
            pat = (d.get("@ObjectModel.modelingPattern") or {}).get("#")
            is_view = "query" in d
            m = self.meta.get(name, {})
            tc = m.get("type", 3 if is_view else 9)
            remote = tc == 8 or (tc is None)
            cols = [column_from_csn(n, e, remote=remote) for n, e in d["elements"].items() if e.get("type") != "cds.Association"]
            for i, c in enumerate(cols):
                c.index_order = i
            sd = SourceDef(name=name, label=d.get("@EndUserText.label", name), kind="view" if is_view else "table", type_code=tc,
                           category=m.get("category", PATTERN_CATEGORY.get(pat)), columns=cols, origin=origin,
                           modification_date=m.get("mod", 0), deployment_date=m.get("dep", 0), object_status=str(m.get("status", "1")),
                           props=dict(m.get("props", {})))
            usage = {"ANALYTICAL_DIMENSION": "dimension", "LANGUAGE_DEPENDENT_TEXT": "text", "PARENT_CHILD_HIERARCHY_NODE_PROVIDER": "hierarchy",
                     "ANALYTICAL_FACT": "fact"}.get(pat, "relational")
            sd.usage = usage
        else:
            raise CatalogError(f"Source {name!r} not in catalog (loaded: {len(self.defs)} objects from {len(self.files)} files). "
                               f"Provide the real export of the source via 'catalog:' in the spec.")
        for k, v in ov.items():
            if k in ("type_code", "category", "modification_date", "deployment_date", "label", "object_status"):
                if v is not None:
                    setattr(sd, k, v)
            elif k == "props":
                sd.props.update(v)
        return sd
