"""Round trip over many files, with statistics."""
from __future__ import annotations

import glob
import json
import os
import time
import traceback
from collections import Counter

from . import roundtrip


def find_files(root: str) -> list[str]:
    if os.path.isfile(root):
        return [root]
    out = []
    for dp, dn, fn in os.walk(root):
        for f in sorted(fn):
            if f.endswith(".json"):
                out.append(os.path.join(dp, f))
    return sorted(out)


def load_csn(path: str):
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    if isinstance(d, dict) and "csn" in d and "definitions" not in d and isinstance(d["csn"], dict):
        d = d["csn"]
    if not isinstance(d, dict) or "editorSettings" not in d:
        return None
    if not any(isinstance(e, dict) and "uiModel" in e for e in d["editorSettings"].values()):
        return None
    return d


def run(paths: list[str], use_extra: bool = True, regen_query: bool = False, verbose: bool = False) -> dict:
    stats = {"files": 0, "skipped": 0, "views": 0, "ui_ok": 0, "def_ok": 0, "query_ok": 0, "errors": [], "props": Counter(),
             "def_props": Counter(), "failed_views": [], "warnings": Counter(), "time": 0.0, "objects": 0, "orphans": 0, "extras": Counter(), "props_total": 0, "qcols": 0, "qshape": 0, "qn": 0}
    t0 = time.time()
    for p in paths:
        try:
            csn = load_csn(p)
        except Exception as e:
            stats["skipped"] += 1
            continue
        if csn is None:
            stats["skipped"] += 1
            continue
        stats["files"] += 1
        try:
            from . import parser as _p
            for v in _p.parse_package(csn).views:
                stats["extras"].update(roundtrip.extras_of(v))
                stats["props_total"] += sum(len(o) for o in roundtrip.reachable(_p.load_ui(csn["editorSettings"][v.name])).values())
            res = roundtrip.roundtrip_csn(csn, use_extra=use_extra, regen_query=regen_query)
        except Exception as e:
            stats["errors"].append((p, f"{type(e).__name__}: {e}", traceback.format_exc().splitlines()[-3:]))
            continue
        for r in res:
            stats["views"] += 1
            stats["objects"] += r["ui"]["objects_a"]
            stats["orphans"] += r["ui"]["orphans"]
            stats["ui_ok"] += r["ui_equal"]
            stats["def_ok"] += r["def_equal"]
            stats["query_ok"] += r["query_equal"]
            if r.get("query_cols_equal") is not None:
                stats["qn"] += 1
                stats["qcols"] += bool(r["query_cols_equal"])
                stats["qshape"] += bool(r["query_shape_equal"])
            if not r["ui_equal"]:
                stats["props"].update(r["ui"]["props"])
                stats["failed_views"].append((p, r["view"]))
            for d in r["def_diff"]:
                key = d.split(":")[0]
                parts = key.split("/")
                stats["def_props"][(("/".join(parts[:2]) if len(parts) > 2 and parts[1] != "elements" else "/elements/*/" + parts[-1]) if len(parts) > 2 else key, d.split(": ")[-1])] += 1
            for w in r["warnings"]:
                stats["warnings"][w.split(":")[0][:50]] += 1
    stats["time"] = time.time() - t0
    return stats


def report(st: dict) -> str:
    n = max(st["views"], 1)
    L = [f"Files: {st['files']} (skipped: {st['skipped']}), Views: {st['views']}, uiModel objects: {st['objects']} (+{st['orphans']} orphaned, not compared), Errors: {len(st['errors'])}, Time: {st['time']:.1f}s",
         f"uiModel equal:    {st['ui_ok']}/{st['views']} = {100*st['ui_ok']/n:.1f}%",
         f"Definition equal: {st['def_ok']}/{st['views']} = {100*st['def_ok']/n:.1f}% (without query)",
         f"query equal:      {st['query_ok']}/{st['views']} = {100*st['query_ok']/n:.1f}%"]
    if st["qn"]:
        L.append(f"query regenerated (--regen-query) vs original: column names equal {st['qcols']}/{st['qn']} = {100*st['qcols']/st['qn']:.1f}%, "
                 f"structure (join/SET/groupBy/where/mixin/having) equal {st['qshape']}/{st['qn']} = {100*st['qshape']/st['qn']:.1f}%, exact {st['query_ok']}/{st['qn']}")
    if st["extras"]:
        ex = sum(v for (w, k), v in st["extras"].items() if not w.endswith("(props)") and not w.startswith("Definition"))
        pr = sum(v for (w, k), v in st["extras"].items() if w.endswith("(props)"))
        L.append(f"Typing: {st['props_total']} uiModel properties, of which unknown/untyped (extra): {ex} ({100*ex/max(st['props_total'],1):.2f}%), "
                 f"in property bags (props: Entity/Output flags): {pr} ({100*pr/max(st['props_total'],1):.2f}%)")
        L.append("most frequent untyped properties: " + ", ".join(f"{w}.{k} x{v}" for (w, k), v in st["extras"].most_common(10)))
    if st["props"]:
        L.append("Differing uiModel properties (class, property, kind): count")
        for k, c in st["props"].most_common(25):
            L.append(f"  {k}: {c}")
    if st["def_props"]:
        L.append("Differing definition paths: count")
        for k, c in st["def_props"].most_common(25):
            L.append(f"  {k}: {c}")
    if st["warnings"]:
        L.append("Parser warnings: " + ", ".join(f"{k} x{c}" for k, c in st["warnings"].most_common(8)))
    for p, m, tb in st["errors"][:10]:
        L.append(f"ERROR {p}: {m} {tb}")
    return "\n".join(L)
