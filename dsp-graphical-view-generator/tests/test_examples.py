"""The runnable example specs (examples/*.yaml): they build cleanly, are deterministic and survive the round trip."""
import glob
import json
import os

from helpers import ROOT
from dsp_gv import emitter, roundtrip, spec, validator

EXAMPLES = os.path.join(ROOT, "examples")
SPECS = sorted(glob.glob(os.path.join(EXAMPLES, "[0-9][0-9]_*.yaml")))


def test_examples_exist():
    assert len(SPECS) >= 5


def test_examples_build_without_findings():
    for sp in SPECS:
        res = spec.build_file(sp)
        for v in res.package.views:
            issues = validator.validate_view(v, res.naming if res.naming.enabled else None)
            bad = [i for i in issues if i.level in ("error", "warning")]
            assert not bad, (os.path.basename(sp), v.name, [str(i) for i in bad])


def test_examples_deterministic_and_roundtrip():
    for sp in SPECS:
        a = json.dumps(emitter.emit_package(spec.build_file(sp).package), sort_keys=True)
        b = json.dumps(emitter.emit_package(spec.build_file(sp).package), sort_keys=True)
        assert a == b, sp
        for r in roundtrip.roundtrip_csn(json.loads(a)):
            assert r["ui_equal"] and r["def_equal"], (os.path.basename(sp), r["view"])


def test_example_features_present():
    """Each example proves one feature family; the generated CSN really contains it."""
    def kinds(name):
        res = spec.build_file(os.path.join(EXAMPLES, name))
        return {n.kind for v in res.package.views for n in v.nodes}, res
    k, _ = kinds("01_basics.yaml")
    assert {"projection", "filter", "calc", "aggregation"} <= k
    k, _ = kinds("02_joins_unions.yaml")
    assert {"join", "union"} <= k
    k, res = kinds("03_star_schema.yaml")
    assert {v.output.category for v in res.package.views} >= {"TEXT", "HIERARCHY", "DIMENSION", "SQLFACT"}
    assert [v for v in res.package.views if v.name == "SalesFact"][0].associations
    _, res = kinds("04_advanced.yaml")
    two = [v for v in res.package.views if v.name == "CostCenterTwoTrees"][0]
    assert len(two.output.hierarchies) == 2
    cross = [v for v in res.package.views if v.name == "OrdersInEur"][0]
    assert cross.contexts and cross.contexts[0].space == "SHARED_SPACE"
    param = [v for v in res.package.views if v.name == "OrdersFromDate"][0]
    assert [p.name for p in param.output.parameters] == ["P_FromDate"]


def test_example_having_becomes_filter_after_aggregation():
    res = spec.build_file(os.path.join(EXAMPLES, "01_basics.yaml"))
    v = [x for x in res.package.views if x.name == "AmountPerRegion"][0]
    kinds = [n.kind for n in v.nodes]
    assert kinds.index("aggregation") + 1 == kinds.index("filter")        # filter node directly after the aggregation
    assert [n for n in v.nodes if n.kind == "aggregation"][0].condition == ""
