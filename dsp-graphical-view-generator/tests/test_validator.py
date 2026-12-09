from helpers import FACT_SPEC, TEXT_SPEC, build
from dsp_gv import ir, naming, spec, validator


def _codes(view, **kw):
    return {(i.level, i.code) for i in validator.validate_view(view, **kw)}


def test_filter_needs_predecessor_column():
    bad = dict(TEXT_SPEC, pipeline=[{"id": "p1", "op": "project", "from": "t", "keep": ["REGION", "TXT"]},
                                    {"id": "f1", "op": "filter", "from": "p1", "where": "LANGU = 'EN'"}], output={"from": "f1"})
    v = build([bad]).package.views[0]
    assert ("error", "V004") in _codes(v)


def test_aggregation_requires_aggregated_column():
    v = build([FACT_SPEC]).package.views[0]
    agg = [n for n in v.nodes if n.kind == ir.AGGREGATION][0]
    for c in agg.columns:
        c.aggregated = None
    assert ("error", "V006") in _codes(v)


def test_text_view_without_label_element_warns():
    v = build([TEXT_SPEC]).package.views[0]
    v.output.col("REGION").refs.pop("labelElement")
    assert ("warning", "V009") in _codes(v)


def test_join_mapping_must_point_to_input_elements():
    v = build([FACT_SPEC]).package.views[0]
    j = [n for n in v.nodes if n.kind == ir.JOIN][0]
    j.mappings = [(99, 0)]
    assert ("error", "V009") in _codes(v)


def test_broken_chain_is_found():
    v = build([FACT_SPEC]).package.views[0]
    v.nodes[1].columns[0].succ = 999
    assert ("error", "V002") in _codes(v)


def test_raw_reference_check():
    from dsp_gv import emitter
    v = build([TEXT_SPEC]).package.views[0]
    ui = emitter.emit_ui(v)
    k = [i for i, o in ui.items() if o["classDefinition"].endswith("Filter")][0]
    ui[k]["successorNode"] = "00000000-0000-0000-0000-000000000000"
    assert any(i.code == "V021" for i in validator.check_raw_refs(ui))


def test_spec_errors_are_clear():
    import pytest_free as pf
    pf.raises(spec.SpecError, "unknown input", lambda: build([dict(TEXT_SPEC, pipeline=[{"id": "p", "op": "project", "from": "nix"}])]))
    pf.raises(spec.SpecError, "columns", lambda: build([dict(TEXT_SPEC, output={"from": "p2", "keys": ["NIX"]})]))
    pf.raises(spec.SpecError, "op", lambda: build([dict(TEXT_SPEC, pipeline=[{"id": "p", "op": "magic", "from": "t"}])]))
