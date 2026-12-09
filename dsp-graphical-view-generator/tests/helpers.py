"""Shared test helpers: small synthetic source catalog (no customer data)."""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS = os.path.join(ROOT, "docs")


def el(label, t="cds.String", length=None, key=False, **kw):
    e = {"@EndUserText.label": label, "type": t}
    if length:
        e["length"] = length
    if t == "cds.Decimal":
        e["precision"], e["scale"] = kw.pop("precision", 17), kw.pop("scale", 2)
    if key:
        e["key"] = True
        e["notNull"] = True
    e.update(kw)
    return e


SOURCES = {
    "definitions": {
        "T_SALES": {"kind": "entity", "@EndUserText.label": "Sales", "@ObjectModel.modelingPattern": {"#": "DATA_STRUCTURE"},
                    "@ObjectModel.supportedCapabilities": [{"#": "DATA_STRUCTURE"}],
                    "elements": {"ID": el("ID", length=8, key=True), "REGION": el("Region", length=4), "COUNTRY": el("Country", length=3),
                                 "AMOUNT": el("Amount", "cds.Decimal"), "QTY": el("Quantity", "cds.Decimal"), "DAY": el("Day", "cds.Date")}},
        "T_REGION": {"kind": "entity", "@EndUserText.label": "Region", "@ObjectModel.modelingPattern": {"#": "ANALYTICAL_DIMENSION"},
                     "@ObjectModel.supportedCapabilities": [{"#": "ANALYTICAL_DIMENSION"}],
                     "elements": {"REGION": el("Region", length=4, key=True, **{"@Analytics.dimension": True}),
                                  "NAME": el("Name", length=40, **{"@Analytics.dimension": True})}},
        "T_REGION_TXT": {"kind": "entity", "@EndUserText.label": "Region text", "@ObjectModel.modelingPattern": {"#": "LANGUAGE_DEPENDENT_TEXT"},
                         "@ObjectModel.supportedCapabilities": [{"#": "LANGUAGE_DEPENDENT_TEXT"}],
                         "elements": {"REGION": el("Region", length=4, key=True), "LANGU": el("Language", length=2, key=True, **{"@Semantics.language": True}),
                                      "TXT": el("Text", length=40, **{"@Semantics.text": True})}},
    }
}


def catalog():
    from dsp_gv.catalog import Catalog
    c = Catalog()
    c.add_dict(json.loads(json.dumps(SOURCES)), "synthetic")
    c.meta["T_SALES"] = {"mod": 1700000000001, "dep": 1700000000002, "status": "1", "type": 9}
    return c


def build(spec_views, package=None):
    from dsp_gv import spec
    return spec.build_spec({"package": package or {}, "views": spec_views}, ".", catalog())


TEXT_SPEC = {
    "view": "RegionText", "label": "Region text", "usage": "text",
    "sources": {"t": {"object": "T_REGION_TXT"}},
    "pipeline": [{"id": "p1", "op": "project", "from": "t"}, {"id": "f1", "op": "filter", "from": "p1", "where": "LANGU = 'EN'"},
                 {"id": "p2", "op": "project", "from": "f1", "keep": ["REGION", "LANGU", "TXT"]}],
    "output": {"from": "p2", "keys": ["REGION", "LANGU"], "labels": {"REGION": "TXT"}},
}
FACT_SPEC = {
    "view": "SalesFact", "label": "Sales fact", "usage": "fact",
    "sources": {"s": {"object": "T_SALES"}, "r": {"object": "T_REGION"}},
    "pipeline": [
        {"id": "ps", "op": "project", "from": "s", "keep": ["REGION", "AMOUNT", "DAY"]},
        {"id": "pr", "op": "project", "from": "r", "keep": {"REGION": "R_REGION", "NAME": "R_NAME"}},
        {"id": "j", "op": "join", "left": "ps", "right": "pr", "type": "left", "on": [["REGION", "R_REGION"]]},
        {"id": "c", "op": "calc", "from": "j", "add": [{"name": "ORDER_YEAR", "type": "string(4)", "label": "Year", "expr": "LEFT(TO_VARCHAR(DAY), 4)"}]},
        {"id": "p2", "op": "project", "from": "c", "keep": ["REGION", "R_NAME", "ORDER_YEAR", "AMOUNT"]},
        {"id": "ag", "op": "aggregate", "from": "p2", "measures": {"AMOUNT": "SUM"}},
    ],
    "output": {"from": "ag", "associations": [{"name": "_Region", "target": "T_REGION", "kind": "dimension", "on": {"REGION": "REGION"}}]},
}
