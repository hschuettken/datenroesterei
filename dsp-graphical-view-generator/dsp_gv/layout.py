"""Layout engine: symbols and arrows (spec ch. 4).

Rules
-----
* Entity 160x40, Output 140x40, all other nodes 48x32 (top-left corner = x/y).
* Column per depth d (longest input path): ``x = -212 + sum(maxWidth(k) + 60)``.
* Arrow: ``x1 = source.x + width, y1 = source.yc``; ``x2 = target.x, y2 = target.y + 32*(i+1)/(n+1)``
  (Output: ``y + 20``). If ``y1 == y2`` two points, otherwise four with a bend at ``xm = (x1+x2)/2``.
* Straight arrows also for multi-input nodes: input 0 (left chain) is placed so that its arrow is
  exactly horizontal (center ``= target.y + 32/(n+1)``); every further input gets its own lane
  (spacing 100) and receives the bent arrow. This keeps every single chain from Entity to Output straight.
"""
from __future__ import annotations

from . import ir
from .ir import Arrow, Symbol, View
from .props import FONT

W = {ir.ENTITY: 160, ir.OUTPUT: 140}
H = {ir.ENTITY: 40, ir.OUTPUT: 40}
GAP = 60
X0 = -212
LANE = 100


def _w(n) -> int:
    return W.get(n.kind, 48)


def _h(n) -> int:
    return H.get(n.kind, 32)


def fmt(v: float):
    v = round(v, 3)
    return int(v) if v == int(v) else v


def _pts(x1, y1, x2, y2) -> str:
    if abs(y1 - y2) < 0.002:
        return f"{fmt(x1)},{fmt(y1)} {fmt(x2)},{fmt(y2)}"
    xm = (x1 + x2) / 2
    return f"{fmt(x1)},{fmt(y1)} {fmt(xm)},{fmt(y1)} {fmt(xm)},{fmt(y2)} {fmt(x2)},{fmt(y2)}"


def ensure_layout(view: View) -> None:
    """Computes the layout if a symbol or an arrow is missing."""
    for n in view.nodes:
        if n.symbol is None or len(n.arrows) != len(n.inputs):
            layout(view)
            return


def layout(view: View) -> None:
    by = {n.name: n for n in view.nodes}
    depth: dict[str, int] = {}

    def dep(n) -> int:
        if n.name not in depth:
            depth[n.name] = 0 if not n.inputs else max(dep(by[i]) for i in n.inputs) + 1
        return depth[n.name]

    for n in view.nodes:
        dep(n)
    xs: dict[int, float] = {}
    x = X0
    for d in range(max(depth.values()) + 1):
        col = [n for n in view.nodes if depth[n.name] == d]
        xs[d] = x
        x += (max(_w(n) for n in col) if col else 48) + GAP

    # lanes
    lanes: dict[str, int] = {}
    counter = [0]
    yc: dict[str, float] = {}

    def walk(n, lane: int, center: float) -> None:
        lanes[n.name] = lane
        yc[n.name] = center
        k = len(n.inputs)
        top = center - _h(n) / 2
        for i, inp in enumerate(n.inputs):
            if i == 0:
                # horizontal arrow: center of the input = target.y + 32*(1)/(k+1) (Output: +20)
                c0 = top + (20 if n.kind == ir.OUTPUT else 32 / (k + 1))
                walk(by[inp], lane, c0)
            else:
                counter[0] += 1
                walk(by[inp], counter[0], counter[0] * LANE)

    out = view.output
    walk(out, 0, 0.0)
    for n in view.nodes:                      # catch unreachable (broken) nodes
        if n.name not in yc:
            counter[0] += 1
            walk(n, counter[0], counter[0] * LANE)

    ent_no = 0
    for n in view.nodes:
        top = yc[n.name] - _h(n) / 2
        props: dict = {}
        if n.kind == ir.ENTITY:
            ent_no += 1
            props = {"name": f"Entity Symbol {ent_no}", "width": 160, "height": 40, "displayName": f"Entity Symbol {ent_no}"}
        elif n.kind == ir.OUTPUT:
            props = {"width": 140, "height": 40}
        else:
            props = {"font": FONT}
        n.symbol = Symbol(x=fmt(xs[depth[n.name]]), y=fmt(top), props=props)
    for n in view.nodes:
        n.arrows = []
        k = len(n.inputs)
        for i, inp in enumerate(n.inputs):
            s = by[inp]
            x1, y1 = s.symbol.x + _w(s), s.symbol.y + _h(s) / 2
            x2 = n.symbol.x
            y2 = n.symbol.y + (20 if n.kind == ir.OUTPUT else 32 * (i + 1) / (k + 1))
            a = Arrow(points=_pts(x1, y1, x2, y2), props={"contentOffsetX": 5, "contentOffsetY": 5})
            if n.kind == ir.JOIN:
                a.has_object = True
                if i == 1:
                    a.is_left_input = False
            n.arrows.append(a)
