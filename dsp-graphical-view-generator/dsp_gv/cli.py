"""Command line: ``python3 -m dsp_gv <build|inspect|validate|roundtrip|corpus|new|profiles> ...``

Exit codes: 0 = ok, 1 = findings (validation errors, round-trip differences), 2 = usage/spec/file error.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Optional

from . import __version__
from . import corpus as corpus_mod
from . import emitter, parser, profiles as profiles_mod, scaffold, spec as spec_mod, validator
from .naming import NamingConfig


def _naming(arg: Optional[str], base_dir: str = ".") -> Optional[NamingConfig]:
    """``--profile`` argument (``name``, ``name:SOLUTION`` or file) -> NamingConfig (None = no name checks)."""
    if not arg:
        return None
    prof = profiles_mod.load_profile(arg, base_dir)
    return NamingConfig.from_dict(prof["naming"]) if prof["naming"] else None


def _load(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    if "csn" in d and "definitions" not in d and isinstance(d["csn"], dict):
        d = d["csn"]
    return d


def _paths(args: list[str]) -> list[str]:
    """Files and folders (searched recursively for *.json) -> list of files."""
    out: list[str] = []
    for a in args:
        out += corpus_mod.find_files(a) if os.path.isdir(a) else [a]
    return out


def _dump(obj, path: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1, ensure_ascii=False)
        f.write("\n")


def _print_issues(issues, min_level="info") -> tuple[int, int]:
    order = {"error": 0, "warning": 1, "info": 2}
    e = w = 0
    for i in sorted(issues, key=lambda i: order[i.level]):
        if order[i.level] <= order[min_level]:
            print(i)
        e += i.level == "error"
        w += i.level == "warning"
    return e, w


def cmd_build(a) -> int:
    res = spec_mod.build_file(a.spec, a.profile)
    out = a.output
    naming = res.naming if res.naming.enabled else None
    errs = warns = 0
    for v in res.package.views:
        issues = validator.validate_view(v, naming)
        for w in v.warnings:
            issues.append(validator.Issue("info", "P001", v.name, w))
        e, w = _print_issues(issues, "info" if a.verbose else "warning")
        errs, warns = errs + e, warns + w
    if errs and not a.force:
        print(f"{errs} errors - nothing written (--force writes anyway)", file=sys.stderr)
        return 1
    if a.strict and warns:
        print(f"{warns} warnings (--strict) - nothing written", file=sys.stderr)
        return 1
    for path, why in res.catalog.skipped:
        print(f"WARNING catalog: {path} skipped ({why})", file=sys.stderr)
    pname = write_package(res, out, os.path.splitext(os.path.basename(a.spec))[0], a.lang, overwrite=a.overwrite)
    print(f"{len(res.package.views)} views -> {out} ({pname}_ALL.json, {IMPORT_README[a.lang]}); {errs} errors, {warns} warnings")
    return 1 if errs else 0           # a forced build still reports the errors in the exit code


def _safe_name(name: str) -> str:
    """Object/package names become file names: no path separators, no hidden or relative names."""
    if not name or name in (".", "..") or name.startswith(".") or any(c in name for c in "/\\\0:"):
        raise ValueError(f"name {name!r} cannot be used as a file name (path separators, leading dot and ':' are not allowed)")
    return name


def write_package(res, out: str, default_name: str, lang: str = "en", overwrite: bool = False) -> str:
    """Write one file per view plus the whole package (``<name>_ALL.json``) and the import order (``README_import_order.md``;
    ``README_Importreihenfolge.md`` with ``lang="de"``). With ``overwrite=False`` existing files with different content are an error."""
    full = emitter.emit_package(res.package)
    files: dict[str, str] = {}

    def dump(obj, name: str) -> None:
        path = os.path.join(out, _safe_name(name))
        if path in files:
            raise ValueError(f"two outputs would be written to the same file {name!r} (view/package/DAC names collide)")
        files[path] = json.dumps(obj, indent=1, ensure_ascii=False) + "\n"
    for v in res.package.views:
        one = {"definitions": {}, "editorSettings": {}}
        for k, d in full["definitions"].items():
            if k == v.name or (d.get("kind") == "context" and any(c.name == k for c in v.contexts)):
                one["definitions"][k] = d
        one["editorSettings"][v.name] = full["editorSettings"][v.name]
        dump(one, f"{v.name}.json")
    for k, d in res.package.defs_extra.items():          # DAC objects and tables without uiModel: own file
        if "@DataWarehouse.dataAccessControl.definition" in d:
            dump({"definitions": {k: d}}, f"{k}.json")
    pname = res.meta.get("name") or default_name
    dump(full, f"{pname}_ALL.json")
    files[os.path.join(out, IMPORT_README[lang])] = import_readme(res, pname, lang)           # fixed name, cannot collide with *.json
    if not overwrite:
        clash = [p for p, text in files.items() if os.path.exists(p) and open(p, encoding="utf-8").read() != text]
        if clash:
            raise FileExistsError(f"{len(clash)} existing file(s) would change, e.g. {clash[0]} (use --overwrite)")
    os.makedirs(out, exist_ok=True)
    for p, text in files.items():
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
    return pname


IMPORT_README = {"en": "README_import_order.md", "de": "README_Importreihenfolge.md"}
_README_TEXT = {
    "de": ("Importreihenfolge", [
        "Erst mit einem kleinen Paket testen (Data Builder -> Import CSN/JSON), pruefen dass die View **grafisch** oeffnet und keine Meldung",
        "'source hat sich geaendert' erscheint, deployen, dann weiter. Mehrere Objekte pro Datei sind moeglich (DSP loest Abhaengigkeiten",
        "innerhalb der Datei auf); `*_ALL.json` enthaelt alle Views, die Einzeldateien je eine."],
        ["#", "View", "Verwendung", "Abhaengig von (Paket)", "Abhaengig von (extern, muss im Tenant liegen)"]),
    "en": ("Import order", [
        "Test with one small package first (Data Builder -> Import CSN/JSON), check that the view opens **graphically** and that no",
        "'source has changed' message appears, deploy, then continue. Several objects per file are possible (DSP resolves dependencies",
        "inside the file; across files they must be imported earlier); `*_ALL.json` holds all views, the single files one each."],
        ["#", "View", "Usage", "Depends on (package)", "Depends on (external, must exist in the tenant)"]),
}


def import_readme(res, pname: str, lang: str = "en") -> str:
    title, intro, cols = _README_TEXT[lang]
    L = [f"# {title} `{pname}`", "", *intro, "", "| " + " | ".join(cols) + " |", "|---|---|---|---|---|"]
    by = {v.name: v for v in res.package.views}
    for i, n in enumerate(res.order, 1):
        d = res.deps[n]
        L.append(f"| {i} | `{n}` | {by[n].usage} | {', '.join('`'+x+'`' for x in d['package']) or '-'} | {', '.join('`'+x+'`' for x in d['external']) or '-'} |")
    L.append("")
    return "\n".join(L)


def cmd_inspect(a) -> int:
    for path in _paths(a.csn):
        pkg = parser.parse_package(_load(path))
        for v in pkg.views:
            o = v.output
            print(f"== {v.name}  [{v.usage}]  {v.label!r}  Output.dataCategory={o.category}  external={v.external}")
            by = {n.name: n for n in v.nodes}
            for n in v.nodes:
                extra = ""
                if n.kind == "filter":
                    extra = f" where {n.condition!r}"
                elif n.kind == "aggregation":
                    extra = f" having {n.condition!r}" if n.condition else ""
                elif n.kind == "join":
                    extra = f" {n.join_type or 'inner'} on {[(by[n.inputs[0]].columns[l].new_name, by[n.inputs[1]].columns[r].new_name) for l, r in n.mappings if l is not None and r is not None]}"
                elif n.kind == "entity":
                    extra = f" type={n.src.type_code} category={n.src.category} mod={n.src.modification_date}"
                elif n.kind == "union":
                    extra = " all" if n.union_all else " distinct"
                print(f"  {n.kind:11} {n.name!r:40} <- {n.inputs}  {len(n.columns)} columns{extra}")
                if a.columns:
                    for c in n.columns:
                        fl = [k for k, x in (("key", c.key), ("dim", c.dimension), ("meas", c.measure), ("agg", c.aggregated), ("removed", c.removed), ("calc", c.calculated)) if x]
                        print(f"      {c.new_name:30} {c.type}({c.length or c.precision or ''}) {','.join(fl)} {c.expression or ''}")
            for ass in v.associations:
                print(f"  assoc {ass.name} -> {ass.target} ({ass.target_kind}) {ass.mappings}")
            for h in o.hierarchies:
                print(f"  hierarchy {h.name}: parent={h.parent} child={h.child}")
            for p in o.parameters:
                print(f"  param {p.name} {p.dtype or 'string'} default={p.default_value!r}")
            if v.dacs:
                print(f"  dac {[d.name for d in v.dacs]}")
        other = [k for k, d in pkg.defs_extra.items()]
        if other:
            print(f"other definitions: {other[:12]}")
    return 0


def cmd_validate(a) -> int:
    naming = _naming(a.profile)
    errs = warns = 0
    for path in _paths(a.csn):
        if len(a.csn) > 1 or os.path.isdir(a.csn[0]):
            print(f"-- {path}")
        e, w = _print_issues(validator.validate_csn(_load(path), naming), "info" if a.verbose else "warning")
        errs, warns = errs + e, warns + w
    print(f"{errs} errors, {warns} warnings")
    return 1 if errs or (a.strict and warns) else 0


def cmd_roundtrip(a) -> int:
    from . import roundtrip
    bad = 0
    for path in _paths(a.csn):
        for r in roundtrip.roundtrip_csn(_load(path), use_extra=not a.no_extra, regen_query=a.regen_query):
            ok = r["ui_equal"] and r["def_equal"]
            bad += not ok
            print(f"{'OK  ' if ok else 'DIFF'} {r['view']}: uiModel {'equal' if r['ui_equal'] else 'DIFFERS'}, definition {'equal' if r['def_equal'] else 'DIFFERS'}, query {'equal' if r['query_equal'] else 'different'}")
            if not r["ui_equal"]:
                for k, c in r["ui"]["props"].most_common(15):
                    print(f"     {k}: {c}")
                for s in r["ui"]["samples"][:5]:
                    print(f"     sample: {s}")
            for d in r["def_diff"][:15]:
                print(f"     {d}")
    return 1 if bad else 0


def cmd_corpus(a) -> int:
    paths = []
    for root in a.dirs:
        paths += corpus_mod.find_files(root)
    st = corpus_mod.run(paths, use_extra=not a.no_extra, regen_query=a.regen_query)
    print(corpus_mod.report(st))
    if a.failed:
        for p, v in st["failed_views"]:
            print("  differs:", p, v)
    return 0 if st["ui_ok"] == st["views"] and st["def_ok"] == st["views"] and not st["errors"] else 1


def cmd_new(a) -> int:
    files = scaffold.create(a.directory, a.name or os.path.basename(os.path.abspath(a.directory)), a.space, a.profile, a.force)
    for f in files:
        print("created", f)
    print(f"next: cd {a.directory} && python3 -m dsp_gv build specs/01_first_view.yaml -o out/01_first_view")
    return 0


def cmd_profiles(a) -> int:
    found = profiles_mod.list_profiles(a.dir)
    if not found:
        print("no profiles found (search path: " + ", ".join(profiles_mod.search_dirs(a.dir)) + ")")
    for name, path, desc in found:
        print(f"{name:20} {path}  {desc}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="dsp_gv", description="Generator/parser/validator for graphical SAP Datasphere views (CSN with editorSettings.uiModel)")
    ap.add_argument("--version", action="version", version=f"dsp_gv {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="spec (YAML/JSON) -> CSN files (one per view + <package>_ALL.json + import order)")
    b.add_argument("spec")
    b.add_argument("-o", "--output", required=True)
    b.add_argument("--profile", help="default profile NAME[:SOLUTION] or file, used when the spec names none")
    b.add_argument("--lang", choices=("en", "de"), default="en", help="language (and file name) of the import-order README: en -> README_import_order.md, de -> README_Importreihenfolge.md")
    b.add_argument("--strict", action="store_true", help="warnings are errors")
    b.add_argument("--force", action="store_true", help="write despite validation errors where generation is still possible (the exit code stays 1)")
    b.add_argument("--overwrite", action="store_true", help="replace existing output files that differ (default: refuse)")
    b.add_argument("-v", "--verbose", action="store_true")
    b.set_defaults(fn=cmd_build)
    i = sub.add_parser("inspect", help="show nodes, columns and associations of CSN files")
    i.add_argument("csn", nargs="+", help="files or folders")
    i.add_argument("--columns", action="store_true")
    i.set_defaults(fn=cmd_inspect)
    v = sub.add_parser("validate", help="check reference integrity and DSP rules (exit 1 on errors)")
    v.add_argument("csn", nargs="+", help="files or folders")
    v.add_argument("--profile", help="NAME[:SOLUTION] or file: also run the profile's naming checks")
    v.add_argument("--strict", action="store_true", help="warnings are errors")
    v.add_argument("-v", "--verbose", action="store_true")
    v.set_defaults(fn=cmd_validate)
    r = sub.add_parser("roundtrip", help="parse -> emit -> compare (ignoring UUIDs)")
    r.add_argument("csn", nargs="+", help="files or folders")
    r.add_argument("--no-extra", action="store_true", help="drop untyped leftovers")
    r.add_argument("--regen-query", action="store_true")
    r.set_defaults(fn=cmd_roundtrip)
    c = sub.add_parser("corpus", help="round trip over many files with statistics")
    c.add_argument("dirs", nargs="+")
    c.add_argument("--no-extra", action="store_true")
    c.add_argument("--regen-query", action="store_true")
    c.add_argument("--failed", action="store_true")
    c.set_defaults(fn=cmd_corpus)
    n = sub.add_parser("new", help="create a project skeleton (profile stub, example source, first spec)")
    n.add_argument("directory")
    n.add_argument("--name", help="project/customer name (default: folder name)")
    n.add_argument("--space", default="MY_SPACE", help="target space (default MY_SPACE)")
    n.add_argument("--profile", help="profile name (default: slug of the name)")
    n.add_argument("--force", action="store_true", help="overwrite existing files")
    n.set_defaults(fn=cmd_new)
    p = sub.add_parser("profiles", help="list profiles on the search path")
    p.add_argument("dir", nargs="?", default=".", help="folder to start the search from (default .)")
    p.set_defaults(fn=cmd_profiles)
    a = ap.parse_args(argv)
    try:
        return a.fn(a)
    except (spec_mod.SpecError, profiles_mod.ProfileError, KeyError, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    except (OSError, json.JSONDecodeError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    except (TypeError, AttributeError, IndexError) as e:        # structurally malformed spec or CSN input
        print(f"ERROR: malformed input ({type(e).__name__}: {e})", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
