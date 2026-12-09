"""Lessons from real DSP imports/deploys: HAVING, cross-space sources, text views."""
from helpers import FACT_SPEC, TEXT_SPEC, build
from dsp_gv import ir, naming, spec, validator
import pytest_free as pf


def _codes(view, **kw):
    return {(i.level, i.code) for i in validator.validate_view(view, **kw)}


def test_having_becomes_filter_after_aggregation():
    pipe = [dict(s) for s in FACT_SPEC["pipeline"]]
    pipe[-1] = {"id": "ag", "op": "aggregate", "from": "p2", "measures": {"AMOUNT": "SUM"}, "having": "AMOUNT > 100"}
    r = build([dict(FACT_SPEC, pipeline=pipe, output={"from": "ag"})])
    v = r.package.views[0]
    fil = [n for n in v.nodes if n.kind == ir.FILTER and n.condition == "AMOUNT > 100"]
    assert len(fil) == 1, [(n.kind, n.name) for n in v.nodes]
    f = fil[0]
    agg = [n for n in v.nodes if n.kind == ir.AGGREGATION][0]
    assert agg.condition == ""                         # no HAVING on the aggregation node any more
    assert f.inputs == [agg.name]                      # filter sits AFTER the aggregation
    assert v.output.inputs == [f.name]                 # successor (output) now points at the filter
    assert any("having" in w for w in v.warnings)      # note is emitted
    assert not [i for i in validator.validate_view(v) if i.level == "error"]


def test_having_in_csn_is_validator_error():
    v = build([FACT_SPEC]).package.views[0]
    agg = [n for n in v.nodes if n.kind == ir.AGGREGATION][0]
    agg.condition = "AMOUNT > 100"
    assert ("error", "V022") in _codes(v)


def _space_view(name, obj, space=None):
    src = {"object": obj} if space is None else {"object": obj, "space": space}
    return {"view": name, "label": "1: x", "usage": "relational", "sources": {"t": src},
            "pipeline": [{"id": "p", "op": "project", "from": "t"}], "output": {"from": "p"}}


def test_space_is_set_from_mapping():
    r = build([_space_view("Test_Space", "T_REGION_TXT")],
              package={"space": "SPACE_B", "spaces": {"T_REGION_TXT": "SPACE_A"}})
    v = r.package.views[0]
    ent = [n for n in v.nodes if n.kind == ir.ENTITY][0]
    assert ent.src.context == "SPACE_A"
    assert any(c.space == "SPACE_A" for c in v.contexts)
    assert any("automatically" in w for w in v.warnings)


def test_space_same_as_package_needs_no_prefix():
    r = build([_space_view("Test_Same", "T_REGION_TXT")],
              package={"space": "SPACE_A", "spaces": {"T_REGION_TXT": "SPACE_A"}})
    v = r.package.views[0]
    assert not v.contexts and not v.warnings


def test_space_conflict_with_mapping_is_error():
    pf.raises(spec.SpecError, "contradicts", lambda: build(
        [_space_view("Test_Conflict", "T_REGION_TXT", space="SPACE_B")],
        package={"space": "SPACE_A", "spaces": {"T_REGION_TXT": "SPACE_A"}}))


def test_space_explicit_matching_mapping_ok():
    r = build([_space_view("Test_Ok", "T_REGION_TXT", space="SPACE_A")],
              package={"space": "SPACE_B", "spaces": {"T_REGION_TXT": "SPACE_A"}})
    assert r.package.views[0].contexts[0].space == "SPACE_A"


def test_text_view_multiple_text_semantics_warns():
    spec_ = dict(TEXT_SPEC, pipeline=[dict(x) for x in TEXT_SPEC["pipeline"]])
    spec_["pipeline"][2] = {"id": "p2", "op": "project", "from": "f1", "keep": ["REGION", "LANGU", "TXT", "TXT"]} if False else spec_["pipeline"][2]
    v = build([spec_]).package.views[0]
    cols = v.output.columns
    other = [c for c in cols if not c.key][0]
    assert ("warning", "V023") not in _codes(v)
    for c in cols:
        c.semantic = "@Semantics.text" if c.new_name in (other.new_name, "TXT") else c.semantic
    n = len([c for c in cols if c.semantic == "@Semantics.text"])
    if n < 2:                                   # TEXT_SPEC has only one non-key column: force a second text column
        for c in cols:
            if c.semantic != "@Semantics.text":
                c.semantic = "@Semantics.text"
                break
    assert len([c for c in cols if c.semantic == "@Semantics.text"]) >= 2
    assert ("warning", "V023") in _codes(v)
