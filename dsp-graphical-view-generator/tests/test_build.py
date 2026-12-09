import json

from helpers import FACT_SPEC, TEXT_SPEC, build
from dsp_gv import emitter, layout, parser, roundtrip, validator


def test_build_text_and_fact_valid():
    r = build([TEXT_SPEC, FACT_SPEC])
    for v in r.package.views:
        errs = [i for i in validator.validate_view(v) if i.level == "error"]
        assert not errs, errs


def test_build_is_deterministic():
    a = json.dumps(emitter.emit_package(build([TEXT_SPEC, FACT_SPEC]).package), sort_keys=True)
    b = json.dumps(emitter.emit_package(build([TEXT_SPEC, FACT_SPEC]).package), sort_keys=True)
    assert a == b and len(a) > 5000


def test_generated_roundtrip():
    csn = emitter.emit_package(build([TEXT_SPEC, FACT_SPEC]).package)
    for r in roundtrip.roundtrip_csn(csn):
        assert r["ui_equal"] and r["def_equal"], r


def test_rename_keeps_original_name():
    r = build([FACT_SPEC])
    v = r.package.views[0]
    pr = v.node("Projection 2")
    c = [x for x in pr.columns if x.new_name == "R_NAME"][0]
    assert c.name == "NAME"                       # original name stays
    assert [x for x in v.output.columns if x.new_name == "R_NAME"] == [] or v.output.col("R_NAME").name == "NAME"


def test_text_view_label_element():
    v = build([TEXT_SPEC]).package.views[0]
    assert v.output.col("REGION").label_element == "TXT"
    assert v.output.col("TXT").semantic == "@Semantics.text"
    cd = emitter.derive_definition(v)
    assert cd["elements"]["REGION"]["@ObjectModel.text.element"] == [{"=": "TXT"}]


def test_association_pattern():
    v = build([FACT_SPEC]).package.views[0]
    cd = emitter.derive_definition(v)
    assert cd["elements"]["_Region"]["type"] == "cds.Association"
    assert "_Region" in cd["query"]["SELECT"]["mixin"]
    ui = emitter.emit_ui(v)
    classes = [o["classDefinition"].rsplit(".", 1)[-1] for o in ui.values()]
    for c in ("Association", "DimensionNode", "ElementMapping"):
        assert c in classes
    assert v.output.col("REGION").foreign_key == "_Region"


def test_layout_straight_chain_and_multi_input():
    v = build([FACT_SPEC]).package.views[0]
    by = {n.name: n for n in v.nodes}
    for n in v.nodes:
        for k, (inp, a) in enumerate(zip(n.inputs, n.arrows)):
            pts = a.points.split()
            s = by[inp]
            assert float(pts[0].split(",")[0]) == s.symbol.x + layout._w(s)
            assert float(pts[-1].split(",")[0]) == n.symbol.x
            if k == 0:
                assert len(pts) == 2 and pts[0].split(",")[1] == pts[1].split(",")[1], (n.name, a.points)   # input 0 always straight
    # no symbol overlaps another
    boxes = [(n.symbol.x, n.symbol.y, layout._w(n), layout._h(n)) for n in v.nodes]
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            assert a[0] + a[2] <= b[0] or b[0] + b[2] <= a[0] or a[1] + a[3] <= b[1] or b[1] + b[3] <= a[1], (a, b)
    # join arrows: object + isLeftInput only on the right
    j = [n for n in v.nodes if n.kind == "join"][0]
    assert j.arrows[0].has_object and j.arrows[0].is_left_input is None
    assert j.arrows[1].has_object and j.arrows[1].is_left_input is False


def test_straight_arrow_geometry_matches_spec():
    """Entity (-212,-20) 160x40, projection 48x32 at y=-16, arrow from right edge to left edge."""
    v = build([TEXT_SPEC]).package.views[0]
    e = v.nodes[0]
    assert (e.symbol.x, e.symbol.y) == (-212, -20)
    assert v.nodes[1].symbol.y == -16
    assert v.nodes[1].arrows[0].points == "-52,0 8,0"
