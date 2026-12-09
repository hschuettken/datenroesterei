import json

from dsp_gv import expr


def test_where_tokens():
    t = expr.parse("A = 'x' AND B NOT IN ('1','2') AND C IS NOT NULL AND D >= :P")
    assert t == [{"ref": ["A"]}, "=", {"val": "x"}, "and", {"ref": ["B"]}, "not", "in", {"list": [{"val": "1"}, {"val": "2"}]}, "and",
                 {"ref": ["C"]}, "is", "not", "null", "and", {"ref": ["D"]}, ">=", {"ref": ["P"], "param": True}]


def test_functions_and_case():
    t = expr.term("TO_VARCHAR(ADD_MONTHS(CURRENT_DATE, -1), 'YYYYMM')")
    assert t == {"func": "TO_VARCHAR", "args": [{"func": "ADD_MONTHS", "args": [{"func": "CURRENT_DATE"}, {"val": -1}]}, {"val": "YYYYMM"}]}
    c = expr.term("CASE WHEN a = 1 THEN NULL ELSE b END")
    assert c["xpr"][:2] == ["case", "when"] and c["xpr"][-1] == "end" and {"val": None} in c["xpr"]
    assert expr.term("'#'") == {"val": "#"}
    assert expr.term('"/NS/FIELD"') == {"ref": ["/NS/FIELD"]}


def test_identifiers():
    assert expr.identifiers("CASE WHEN a=1 THEN UPPER(b) END AND c IN ('x')") == {"a", "b", "c"}


def test_query_shapes():
    from helpers import FACT_SPEC, build
    v = build([FACT_SPEC]).package.views[0]
    from dsp_gv.query import build_query
    q = json.dumps(build_query(v))
    for part in ('"join": "left"', '"groupBy"', '"mixin"', '"func": "SUM"', '"cds.Association"'):
        assert part in q, part
