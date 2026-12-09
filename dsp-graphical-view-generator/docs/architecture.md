# dsp_gv architecture

`dsp_gv` is a generator for SAP Datasphere (DSP) graphical views. This document describes its layered design, the reasons for it, and how it is tested. The file format it targets is described in `uimodel-format.md`.

## 1. Goal

A declarative spec (YAML/JSON) describes a view **functionally**: sources, projections, joins, filters, calculations, semantics. The generator turns it into an import-ready CSN file containing `definitions` **and** `editorSettings`. A parser reads real DSP exports back into the same intermediate representation (round trip).

A design that mixes column model, `uiModel`, `definitions`, `query` and layout in a single class does not scale to hierarchies, associations and parameters, and cannot support round-trip tests. Hence the layering below.

## 2. Layers

1. **Spec (YAML).** The input language for developers and consultants. The node list is a **pipeline with named inputs**, not a graph of UUIDs.
2. **Source catalog.** Metadata of the sources: columns, types, labels, `type` code, `dataCategory`, `modificationDate`/`deploymentDate`, associations and hierarchies of the source. It is **not invented**; it is read from a real export of the source (for example the CLI read commands for views and local tables, or the form-based "CSN/JSON" export) and cached. A mismatch between catalog and tenant is the largest source of import problems (DSP reports that the source has changed).
3. **IR (typed intermediate model).** `View{usage, label, params, nodes[], output, assocs[], hierarchies[], dacs[]}`; `Node{kind, name, inputs[], columns[]}` with **column lineage** (`Column{origin, name, label, type, flags}`). Lineage tracking replaces hand-written `successorElement` chains. All validations run on the IR.
4. **Emitter A (`uiModel`).** Produces the objects, the elements per node, `successorElement`/`successorNode`, `Model.nodes` (including DimensionNodes and DACs), symbols and arrows (layout rules from the format reference, section 4).
5. **Emitter B (`definitions`).** Produces `kind`, annotations per semantic usage, `elements` (annotation mapping from the format reference, 6.1), `query` (patterns from 5.3), `mixin`/association elements, `params`, `_meta`.
6. **Parser (round trip).** DSP export -> IR. Mandatory, not optional: a corpus of real exports is only usable as a test base through the parser.
7. **Validator.**
   - Structural: referential integrity, completeness of `Model.nodes`, `successorElement` lies in the `successorNode`, join mappings point at input elements.
   - Functional: an aggregation needs an aggregated column, a text view needs `labelElement`, a filter uses only predecessor columns, association names are unique.
   - Source reconciliation: columns and timestamps against the catalog.

## 3. Why this design

- **IR instead of string building.** `uiModel` and `query` are two views of the same graph, and DSP regenerates the query from the `uiModel` on import. Both emitters must come from the same IR, otherwise they drift apart.
- **Column lineage in the IR.** Almost all elements in an export are copies along the chain (names stay constant). The generator should know exactly *one* column definition and derive the per-node elements from it. The required/optional matrix of element properties per node type decides which flags appear in which node type.
- **Source catalog as input.** `nativeDataType`/`allowedExpressions` (remote only), timestamps and labels of the source are data, not rules.
- **Parser makes the spec testable.** The round trip `export -> IR -> emitter -> compare` against the original export proves the completeness of each emitter feature. Deviations go into a normalization list (for example timestamps, `folderAssignment`, UUIDs, `name` after a rename).
- **Deterministic UUIDs (UUIDv5 from view/node/column).** Output is diffable and idempotent. The parser maps UUIDs to stable IR keys (node: name; column: node + lineage).
- **Layout is separate.** A dedicated "grid" step (format reference, 4.3). It is functionally irrelevant but required for importable symbols, and it can be swapped later (more compact layouts, multi-input fans).

## 4. Declarative spec format (sketch, not code)

```yaml
package: {name: DEMO, catalog: ["sources/*.csn.json"]}
views:
  - view: SalesFactEu
    label: "Sales facts (EU)"
    usage: fact                  # relational | dimension | fact | fact_legacy | text | hierarchy | hierarchy_dir
    sources:
      o: {object: SALES_ORDERS}  # the catalog provides type, columns, timestamps
      r: {object: REGION}
    pipeline:
      - {id: po, op: project, from: o, keep: [REGION, AMOUNT]}
      - {id: pr, op: project, from: r, keep: {REGION: R_REGION}}
      - {id: j, op: join, left: po, right: pr, type: left, on: [[REGION, R_REGION]], cardinality: "*:1"}
      - {id: f, op: filter, from: j, where: "REGION IN ('EU', 'UK')"}
      - {id: ag, op: aggregate, from: f, measures: {AMOUNT: SUM}}
    output:
      from: ag
      associations: [{name: _Region, target: RegionDim, kind: fk, on: {REGION: REGION}}]
```

The complete format with every option is in [`spec-format.md`](spec-format.md).

Rules:

- Node IDs are names. `op` is one of `entity (source)`, `project`, `filter`, `calc`, `aggregate`, `join`, `union`.
- Columns are **never** wired manually with UUIDs.
- Feature flags only where the format reference marks them as observed (join `inner|left`, union `all`, aggregation `sum|max`). Everything else is rejected (unknown values) or accepted with an "untested" warning (known but never observed). A generator that silently guesses gaps produces import errors that only become visible in the tenant.

## 5. Test strategy (lightweight, no containers)

1. **Parser round trip** over a whole corpus of real exports: export -> IR -> uiModel/definitions -> normalization -> structural comparison. Pass/fail per view as a coverage matrix (plain Python scripts).
2. **Golden examples.** One small real CSN per pattern; the generator must reproduce it from the matching spec, byte-equivalent up to normalization.
3. **Invariant check** (format reference, 1.2) as a mandatory validator step in every run.
4. **Tenant test** only through an import by an operator (one CSN, many views; DSP resolves dependencies). The written-back export after import and deploy is parsed as a new corpus entry and compared with the generated output, so new DSP normalizations become visible immediately.

## 6. Scope and risks

- The format is **not publicly documented by SAP**; DSP releases can change properties. The corpus is therefore part of the product: re-run the round trip with every DSP release.
- Features not observed in any real export (join right/full/cross, union distinct, aggregation AVG/MIN/COUNT/HAVING, creating a hierarchy-with-directory view, currency conversion, Intelligent Lookup, analytic-model generation) should be added only after obtaining a reference export (build the view once in the editor, export it via CLI or form). This is the cheapest and safest route.
- Classes that real exports contain but a minimal generator may not yet produce: `Context`, `DataAccessControl`, `ViewDataAccessControl`, DAC `Element`, `LevelBasedHierarchy`, `LevelElement`, `commonmodel.Parameter`, `ReferenceEntity`, `SimpleType`, `CurrencyValue`, `ViewParameter`; and features such as hierarchy with directory, join cardinality, type-4/8/35 entities, `remote`/`localSchema` entities, cross-space (`context`/`alias`), multiple aliases of one entity, measure semantics (`unitTypeElement`, `semanticType`), and `foreignKey`/`foreignText`/`foreignHierarchy`/`labelElement` on arbitrary nodes.
- A generator may emit `query` as a flat SELECT, while DSP writes it back nested. For strict structural equality between write-back and generated output, reproduce the query patterns from the format reference (5.3).
- Customer-specific spec files do not belong in the tool repository; the generator code and anonymized examples do.
