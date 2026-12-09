# dsp_gv - generator for graphical SAP Datasphere views

`dsp_gv` turns a short declarative spec (YAML/JSON) into **import-ready CSN files for graphical views** of SAP Datasphere (Data Builder): `definitions` **and**
`editorSettings.<View>.uiModel`, with a straight-arrow diagram layout. It also reads real DSP exports back into the same intermediate model (round trip),
validates them against the DSP rules we learned from real imports, and ships a project scaffold for a new customer or project.
Python >= 3.10, **no dependencies** (PyYAML only if you write specs as `.yaml`), deterministic (UUIDv5), no network access, no credentials.

Why: without `editorSettings.<View>.uiModel` DSP imports a CSN as an **SQL view**, and the `uiModel` is a flat UUID object graph that nobody wants to write by hand.
The format is not documented by SAP - this tool is based on real exports and on imports into a live tenant (see "Validation status").

> [!CAUTION]
> **Undocumented format. No warranty. Use at your own risk.** The CSN `uiModel` of graphical views is not documented by SAP, can change with any release, and a
> wrong file can be rejected or - worse - imported into a view that looks fine but behaves differently. **Always test an import with one small package first**
> (one view, open it graphically, deploy), then the rest. Features that were not confirmed by an import are marked `untested` below. Test on a non-production tenant.
> Not affiliated with or endorsed by SAP. See [DISCLAIMER.md](../DISCLAIMER.md).

## Install

```bash
cd dsp-graphical-view-generator   # the folder that contains the dsp_gv/ package (in a checkout of this repository)
python3 -m dsp_gv --help     # works from here; or: pip install .  ->  dsp-gv ...
pip install pyyaml           # only for .yaml specs
```

`python3 -I` (isolated mode) ignores the working directory: set `PYTHONPATH` or install the package.

## Quick start

```bash
python3 -m dsp_gv build examples/03_star_schema.yaml -o out/star      # one file per view + <package>_ALL.json + import order
python3 -m dsp_gv validate out/star                                   # reference integrity + DSP rules (exit 1 on errors)
python3 -m dsp_gv inspect out/star/SalesFact.json --columns           # nodes, columns, associations
python3 -m dsp_gv roundtrip out/star                                  # parse -> emit -> compare (ignoring UUIDs)
python3 tests/run_all.py                                              # all tests, no pytest needed
```

New project or customer:

```bash
python3 -m dsp_gv new ~/work/acme --name "Acme Corp" --space ACME_SALES
cd ~/work/acme && python3 -m dsp_gv build specs/01_first_view.yaml -o out/01_first_view
```

`new` creates a README with the workflow, a profile stub, a synthetic example source export (replace it with your real exports), a first spec and a `_spaces.yaml`
for cross-space sources. The skeleton builds without errors or warnings out of the box.

### Command line

| Command | What it does |
|---|---|
| `build SPEC -o DIR [--profile P] [--lang en\|de] [--strict] [--force] [--overwrite] [-v]` | spec -> CSN files. Errors stop the build (`--force` writes anyway and still exits 1), `--strict` makes warnings fatal, `-v` shows hints. Existing output files with different content are refused unless `--overwrite` |
| `validate PATH... [--profile P] [--strict] [-v]` | check CSN files/folders: reference integrity, DSP rules, optional naming checks. Exit 1 on errors |
| `inspect PATH... [--columns]` | show nodes, columns, associations, hierarchies, parameters |
| `roundtrip PATH...` | parse -> emit -> compare without UUIDs; proves that the tool understands a real export |
| `corpus DIR... [--failed]` | round trip over many files with statistics |
| `new DIR [--name N] [--space S] [--profile P] [--force]` | project skeleton |
| `profiles [DIR]` | list the profiles on the search path |

Exit codes: 0 ok, 1 findings (validation errors, round-trip differences), 2 usage/spec/file error.

Python API:

```python
from dsp_gv import spec, emitter, parser, validator
res = spec.build_file("examples/01_basics.yaml")                  # -> BuildResult (package, order, deps, catalog, naming)
issues = [i for v in res.package.views for i in validator.validate_view(v)]
csn = emitter.emit_package(res.package)                           # dict {definitions, editorSettings}
pkg = parser.parse_file("export.json")                            # IR of a real export
```

## Workflow: spec -> build -> validate -> import

1. **Get the real source exports.** In the Data Builder export each source object (table/view) as CSN/JSON (several objects per file are possible) and point
   `package.catalog` at them. Columns, labels, types and the source's `modificationDate`/`deploymentDate` come from there - **nothing is guessed**.
   (Time stamps live in the `uiModel` entity nodes of *other* views; an export of any view that uses the source is enough, otherwise set `package.timestamps`.)
2. **Write the spec** (`docs/spec-format.md`, examples in `examples/`).
3. **Build** and read the findings: `python3 -m dsp_gv build SPEC -o OUT -v`.
4. **Validate** the output: `python3 -m dsp_gv validate OUT`.
5. **Import in this order** (`OUT/README_import_order.md`): dependencies first. In a multi-file import, every dependency must be in the same file or imported earlier,
   otherwise DSP reports "depends on following missing objects". Cross-space sources must be **shared** with the target space in the source space.
6. **Check in DSP:** the view opens graphically, no "source has changed" message, deploy. Then continue with the next package.
7. **Re-export** what DSP wrote back (after import and deploy) and run `roundtrip`/`corpus` on it from time to time - DSP releases can change the format.

## Profiles: project-specific settings outside the core

The core has **no** built-in customer or naming conventions. Everything project-specific lives in a profile (`profiles/<name>.yaml`):

```yaml
description: Example project
naming:                      # optional naming checks (warnings): see docs/spec-format.md and examples/profiles/
  view_name_regex: '^[A-Z][A-Za-z0-9]*$'
  exposed_suffix: _EXP       # views with this suffix get consumption.external = true automatically
  calc_prefixes: [Calc_]
  param_prefix: P_
spaces: {SOURCE_VIEW: OTHER_SPACE}      # object -> space for cross-space sources
comment_header: |-           # template for @DataWarehouse.comment
  /* Description: {description} */
```

Select it with `package.profile: <name>` in the spec or `--profile <name>[:SOLUTION]` on the command line. Search order: a file path; `profiles/` next to the spec and in its
parent folders; `profiles/` in the tool folder; `$DSP_GV_PROFILES`. Settings in the spec's `package` section override the profile. Without a profile no name is checked.

## Spec format (short)

```yaml
package: {name: DEMO, space: DEMO_SPACE, catalog: ["sources/*.csn.json"]}
views:
  - view: OrdersEu
    label: "Orders of region EU"
    usage: relational            # relational | dimension | fact | fact_legacy | text | hierarchy | hierarchy_dir
    sources: {o: {object: SALES_ORDERS}}
    pipeline:
      - {id: p1, op: project, from: o}                                    # all columns
      - {id: f1, op: filter,  from: p1, where: "REGION = 'EU'"}           # sees only the columns of its direct predecessor
      - {id: p2, op: project, from: f1, keep: {ORDER_ID: ORDER_ID, AMOUNT: NET_AMOUNT}}
    output: {from: p2, keys: [ORDER_ID]}
```

Operations: `project`, `filter`, `calc`, `aggregate`, `join`, `union`; output: keys, labels, hierarchies, parameters, associations (text / hierarchy / dimension / foreign key), data access control.
**Full reference with a minimal example per operation: [`docs/spec-format.md`](docs/spec-format.md).** Runnable examples (invented sales / cost-center domain, synthetic sources): `examples/`.

| Example | Shows |
|---|---|
| `01_basics.yaml` | project, filter, calc (CASE), aggregate, filter after aggregation ("HAVING") |
| `02_joins_unions.yaml` | join (left), union |
| `03_star_schema.yaml` | text view, hierarchy view, dimension with text/hierarchy associations, fact with dimension associations |
| `04_advanced.yaml` | cross-space source, view parameter, two hierarchies on one output |
| `05_naming_profile.yaml` | a profile with naming checks and exposure suffix |

## DSP traps (learned from real imports and deploys)

1. Without `editorSettings.<View>.uiModel` DSP imports an **SQL view**; `definitions` alone is not enough.
2. "Source has changed" on opening a view: entity columns, labels and time stamps must match the real source object -> always read them from a real export (`catalog`).
3. Local tables as source: **no** `nativeDataType`/`allowedExpressions` (remote tables only). A view source that passes remote columns through keeps the native types of **its own real export** - always copy source metadata from a real export, never strip or invent it.
4. A filter sees only the columns of its **direct predecessor**: projection (all columns) -> filter -> projection (remove/rename).
5. An aggregation needs **at least one aggregated column**; pure grouping is rejected (workaround: `MAX` on an extra column).
6. Text view: the key needs `@ObjectModel.text.element` **and** `labelElement` (spec: `labels:`), otherwise "exactly one key attribute with Text/Association".
7. Associations are written **twice**: as element (`type: cds.Association`) and as `mixin` (`on` over `$projection`), plus the editor objects `Association` + `DimensionNode` + `ElementMapping`.
8. Renaming: `name` stays the original name in **all** nodes, only `newName` changes.
9. Join mappings must point at the elements of the join's input nodes (of the upstream projection, if there is one).
10. YAML 1.1 reads the key `on` as boolean - the spec loader fixes this; keep it in mind in your own tooling.
11. Several objects per file are possible (DSP resolves dependencies inside the file); an old SQL view with the same name in the tenant blocks the overwrite.
12. **HAVING on the aggregation node** (`condition`) fails at deploy: `The view ... could not be deployed as the CSN compilation resulted in an invalid SQL.`
    Use a **filter node after the aggregation** (confirmed). The spec loader converts `having:` automatically; the validator reports a CSN with `condition` on an aggregation as error **V022**.
13. **Cross-space source without space prefix** -> `The object X cannot be saved because it depends on following missing objects: ...`. Use `source: {object: X, space: SPACE}`
    (entity `SPACE.X`, alias, `context` with `crossSpace`, `kind: context` definition). The object must be shared with the target space.
14. **Text view with several `@Semantics.text` columns** -> warning `Unused 'Text' Column`. Mark only one column semantically (`columns: {OTHER_TEXT: {semantic: null}}`);
    semantics are passed down from the source view, so reset them explicitly. Validator warning **V023**.
15. `python3 -I -m dsp_gv` does not find the package (isolated mode).

## Validation status

Status words: **confirmed** = imported and deployed in a live Datasphere tenant; **real exports** = only seen in real exports (parser, emitter and round trip handle it, the generator produces it by pattern);
**untested** = can be generated but was never imported; **experimental** = not observed in real exports.

| Feature | Status |
|---|---|
| Entity types: local table, view (no native types); dimension/text views as source | confirmed |
| Remote-table entities (native types), local-schema entities, delta fields | real exports (generator untested) |
| Cross-space source (space prefix, alias, context), object->space map | confirmed |
| Projection / rename / removed columns, projection -> filter -> projection | confirmed |
| Filter with expression; filter after aggregation | confirmed (parameters in filters: untested) |
| Calculated columns (`CASE`, string functions, `LTRIM`) | confirmed |
| Aggregation SUM, MAX (also on strings); AVG/COUNT/MIN | confirmed / untested |
| HAVING on the aggregation node | **fails in DSP** (see trap 12) |
| Union all | confirmed; union distinct experimental |
| Join inner, left, several mappings, cardinality `*:1`, same source twice with alias | confirmed; right/full experimental (cross is not supported) |
| Associations: text, hierarchy, dimension, fact foreign key | confirmed |
| Parent-child hierarchy, several on one output, association onto a multi-hierarchy view | confirmed |
| Hierarchy with directory; level-based hierarchies (as pass-through of source features) | real exports |
| Semantic usages: relational, dimension, text, hierarchy, fact (SQLFACT) | confirmed; fact_legacy (FACT) real exports |
| Key/compound key/representative key, language/text/date semantics, foreign key/text/hierarchy refs | confirmed |
| View parameters (+ reference entities), entity parameters | untested |
| Data access control objects and usage | untested |
| Currency conversion, intelligent lookup, analytic models | not supported |

Round-trip check: a real export is parsed into the intermediate model and emitted again; the object graphs are compared without UUIDs (`roundtrip`, `corpus`). The tool was checked this way
against real exports of graphical views (`uiModel` and definition; the `query` is excluded because DSP rewrites it on save anyway, `--regen-query` compares it as well). The real exports
themselves are not part of this repository; the tests use synthetic sources only. Run `roundtrip` on your own exports to see what the tool understands of them.

## Layout of the package

| Module | Job |
|---|---|
| `ir.py` | dataclasses: `View`, nodes (entity, projection, filter, calc, aggregation, join, union, output), `Column` with column lineage `succ`, `Association`, `DimensionNode`, `Hierarchy`, `ViewParameter`, `DacNode`, `Context`, `Symbol`, `Arrow` |
| `parser.py` | CSN/uiModel -> IR (several views per file) |
| `emitter.py` | IR -> uiModel + definition (annotations per semantic usage, associations as element **and** `mixin`) |
| `layout.py` | symbols and arrows, straight arrows also for join/union |
| `query.py`, `expr.py` | IR -> CSN `query` (SELECT/SET, joins, groupBy, where, mixin); SQL expression -> CSN AST |
| `validator.py`, `naming.py` | reference integrity, DSP rules, optional naming checks and plugins |
| `spec.py`, `catalog.py`, `profiles.py` | spec -> IR; source catalog from real exports; profile loading |
| `scaffold.py` | `new` command |
| `roundtrip.py`, `corpus.py` | round-trip comparison (Weisfeiler-Lehman hash without UUIDs), statistics |
| `cli.py` | command line |

The IR holds each column **once per node** and chains them via `Column.succ`; `successorElement`/`successorNode`, `Model.nodes`, symbols and arrows are produced only by the emitter.
Properties that are not modeled are preserved in `extra`/`props` (lossless round trip). Details: `docs/architecture.md`, `docs/uimodel-format.md`.

## Tests

`python3 tests/run_all.py [filter]` - single process, no pytest, no containers (files are pytest-compatible too; needs PyYAML because the examples and profiles are YAML). Covers the generator on synthetic sources and the example specs, round trip,
layout rules, validator rules, naming checks, profile handling, the CLI and the `new` command.

## Limits

No analytic models, no tables/flows as target objects, no currency conversion, level-based hierarchies only as pass-through of source features, no intelligent lookup.
The source catalog and the time stamps are inputs: without a real export the time stamp stays 0 (warning). The format can change with any DSP release.

## License

Code and documentation in this folder: [MIT](LICENSE). The repository-wide [disclaimer](../DISCLAIMER.md) applies in addition.
