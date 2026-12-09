"""Layout engine against the generated example views: arrow ends exactly on symbol edges, no overlap, input 0 straight."""
import os

from dsp_gv import layout, parser


def _check(view):
    by = {n.name: n for n in view.nodes}
    layout.layout(view)
    problems = []
    for n in view.nodes:
        for k, (inp, a) in enumerate(zip(n.inputs, n.arrows)):
            s = by[inp]
            pts = [tuple(float(x) for x in p.split(",")) for p in a.points.split()]
            if abs(pts[0][0] - (s.symbol.x + layout._w(s))) > 1e-6 or abs(pts[-1][0] - n.symbol.x) > 1e-6:
                problems.append(("edge", n.name, inp))
            if abs(pts[0][1] - (s.symbol.y + layout._h(s) / 2)) > 0.01:
                problems.append(("start-y", n.name, inp))
            want = n.symbol.y + (20 if n.kind == "output" else 32 * (k + 1) / (len(n.inputs) + 1))
            if abs(pts[-1][1] - want) > 0.01:
                problems.append(("target-y", n.name, inp))
            if k == 0 and len(pts) != 2:
                problems.append(("not straight", n.name, inp))
    boxes = [(n.name, n.symbol.x, n.symbol.y, layout._w(n), layout._h(n)) for n in view.nodes]
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            if not (a[1] + a[3] <= b[1] or b[1] + b[3] <= a[1] or a[2] + a[4] <= b[2] or b[2] + b[4] <= a[2]):
                problems.append(("overlap", a[0], b[0]))
    return problems


def _example_csns():
    """Generated example packages (always available) as in-memory CSNs."""
    import glob
    from dsp_gv import emitter, spec
    from helpers import ROOT
    for sp in sorted(glob.glob(os.path.join(ROOT, "examples", "[0-9][0-9]_*.yaml"))):
        yield emitter.emit_package(spec.build_file(sp).package)


def test_layout_on_generated_examples():
    n = 0
    for csn in _example_csns():
        for v in parser.parse_package(csn).views:
            n += 1
            assert not _check(v), (v.name, _check(v)[:3])
    assert n >= 10
