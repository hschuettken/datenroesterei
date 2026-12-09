"""Round trip: a CSN produced by the generator is parsed and emitted again without loss."""
from dsp_gv import emitter, parser, roundtrip


def test_roundtrip_is_not_trivial():
    """A change in the IR must show up in the comparison (the test tests the test)."""
    from helpers import FACT_SPEC, TEXT_SPEC, build
    csn = emitter.emit_package(build([TEXT_SPEC, FACT_SPEC]).package)
    pkg = parser.parse_package(csn)
    v = pkg.views[0]
    for n in v.nodes:
        if n.kind == "filter":
            n.condition += " AND 1=1"
    _, entry = emitter.emit_view(v)
    r = roundtrip.compare_ui(parser.load_ui(csn["editorSettings"][v.name]), parser.load_ui(entry))
    assert not r["equal"]
