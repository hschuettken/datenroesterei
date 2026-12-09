# Spec format reference

A spec is a YAML (or JSON) file that describes graphical views as **pipelines with named inputs** - no UUIDs, no manual
`successorElement` wiring. `python3 -m dsp_gv build <spec> -o <dir>` turns it into import-ready CSN files.
All examples below are runnable: they come from `examples/` (invented sales / cost-center domain, synthetic sources in `examples/sources/`).

YAML needs PyYAML (`pip install pyyaml`); a spec written as `.json` needs nothing.

## File layout

```yaml
package:            # settings for the whole file
  ...
views:              # list of views, built in file order
  - view: ...
dac_objects: [...]  # optional, standalone data access control objects (untested, see "Data access control")
```

## `package`

| Key | Meaning |
|---|---|
| `name` | package name; the combined file is `<name>_ALL.json` (default: spec file name) |
| `space` | target space of the package. Sources in another space need `space:` (see "Cross-space sources") |
| `profile` | profile with project-specific settings (naming rules, object->space map, comment header), see `profiles/` and the README |
| `solution` | shorthand for `naming.solution`; needs a profile or a `naming` section |
| `naming` | naming-check settings inline (same fields as a profile's `naming:`); overrides the profile |
| `spaces` | object -> space map, `{OBJECT: SPACE}`; merged with the profile and with `_spaces.yaml` next to the spec |
| `uses` | list of spec files (relative) that are built first so that their views are known as sources |
| `catalog` | globs (relative to the spec) of **real CSN exports of the source objects**; columns, labels, types and time stamps come from there |
| `timestamps` | `{SOURCE: {mod: <ms>, dep: <ms>, status: "1"}}` modification/deployment time of a source when no export of a view that uses it is available |
| `comment_header` | template for `@DataWarehouse.comment`, placeholder `{description}` |

The sources are never invented: without an export a column list does not exist, and a wrong time stamp makes DSP report "source has changed".

## `views[]`

```yaml
- view: OrdersEu                 # technical name
  label: "Orders of region EU"   # business name
  usage: relational              # relational | dimension | fact | fact_legacy | text | hierarchy | hierarchy_dir
  description: "..."             # goes into the comment header
  external: false                # consumption.external; default: true if the name ends with the profile's exposed_suffix
  folder: null                   # folder assignment
  tags: [finance]                # optional
  comment: "..."                 # full comment instead of the header template
  native_types: true             # nativeDataType on output elements (default true)
  sources: {...}                 # id -> source object (entity node)
  pipeline: [...]                # list of steps
  output: {...}
```

`usage` decides the semantic usage: `relational` = no category, `dimension` = DIMENSION, `fact` = SQLFACT, `fact_legacy` = FACT,
`text` = TEXT, `hierarchy` = HIERARCHY, `hierarchy_dir` = HIERARCHY_WITH_DIRECTORY.

### `sources`

```yaml
sources:
  o: {object: SALES_ORDERS}                       # id o -> object SALES_ORDERS from the catalog (or an earlier view of the package)
  fx: {object: FX_RATES, space: SHARED_SPACE}     # cross-space source
```

Options per source: `object` (default: the id), `space`, `type` (entity type code: 9 local table, 3 view), `label`, `columns: [..]` (subset/order of the source
columns), `overrides: {COLUMN: {attr: value}}`, `props: {alias: ...}`, `mod`/`dep`/`status` (time stamps), `csn: <glob>` (extra export).
Using the same object twice gives automatic aliases `Object(1)`, `Object(2)`.

### Pipeline steps

Every step has `id` (unique, used as `from`/`left`/`right`/`inputs` reference), `op`, and optionally `name` (node title in the editor). Inputs refer to a source id or an earlier step id.
A step sees only the **visible columns of its direct predecessor**. Every source or step can be consumed **once** (no forks: DSP expects exactly one successor per node; to use an object twice, list it twice under `sources`).

#### `project` - projection, rename, remove columns

```yaml
- {id: p1, op: project, from: o}                                   # all columns
- {id: p2, op: project, from: p1, keep: [ORDER_ID, AMOUNT]}        # keep (list) - the rest is removed (isRemoved)
- {id: p3, op: project, from: p1, keep: {AMOUNT: NET_AMOUNT}}      # keep as map: old -> new name
- {id: p4, op: project, from: p1, rename: {AMOUNT: NET_AMOUNT}, drop: [STATUS], prefix: "S_"}
```

Options: `keep` (list or map), `rename` (map), `drop` (list), `prefix`, `suffix`. After a rename `name` stays the original name in all nodes and `newName` is the current one (DSP behavior).
Duplicate names after renaming are an error.

#### `filter`

```yaml
- {id: f1, op: filter, from: p1, where: "REGION = 'EU' AND STATUS <> 'X'"}
- {id: f2, op: filter, from: p1, where: "ORDER_DATE >= :P_FromDate"}      # :PARAM = view parameter
```

`where` is SQL with unqualified column names of the predecessor. A filter needs the column in the predecessor, so put a projection with all columns before it.

#### `calc` - calculated columns

```yaml
- id: c
  op: calc
  from: p1
  add:
    - {name: ORDER_YEAR, type: "string(4)", label: Calendar year, expr: "LEFT(TO_VARCHAR(ORDER_DATE), 4)"}
    - {name: BIG_ORDER, type: "string(1)", label: Big order, expr: "CASE WHEN AMOUNT >= 1000 THEN 'X' ELSE ' ' END"}
```

Per column: `name`, `type` (`string(n)`, `decimal(p,s)`, `integer`, `integer64`, `date`, `time`, `timestamp`, `datetime`, `boolean`, `double`, `decimalfloat`, `binary`; default `string(40)`),
`label`, `expr` (SQL expression, parsed to the CSN expression AST), optional `measure` (aggregation name or true), `key`, `semantic`.
Pass-through columns keep their names.

#### `aggregate`

```yaml
- {id: ag, op: aggregate, from: p1, measures: {AMOUNT: SUM, QTY: MAX}, types: {AMOUNT: "decimal(34,3)"}}
- {id: fl, op: filter, from: ag, where: "AMOUNT >= 10000"}        # "HAVING": a filter node AFTER the aggregation
```

All columns without a function are grouping columns. **At least one aggregated column is required**, otherwise DSP rejects the node.
`having: "<condition>"` is accepted but converted into a filter node after the aggregation (a HAVING condition on the aggregation node fails in DSP with "invalid SQL";
the validator reports such a CSN as error V022).

#### `join`

```yaml
- {id: pr, op: project, from: r, keep: {REGION: R_REGION, NAME: REGION_NAME}}   # rename the right side first: names must be unique
- {id: j, op: join, left: po, right: pr, type: left, on: [[REGION, R_REGION]], cardinality: "*:1"}
```

`type`: `inner` | `left` (confirmed); `right`/`full` are experimental (warning); anything else is an error. `on`: list of `[left column, right column]` pairs (several pairs = AND).
`cardinality`: optional, one of `*:1` (observed), `1:*`, `1:1`, `*:*` (the last three warn: untested). Mappings point at the elements of the input nodes.

#### `union`

```yaml
- {id: u, op: union, inputs: [pa, pb], mode: all, by: name}
- {id: u2, op: union, inputs: [pa, pb], columns: [{name: ID, from: {pa: ORDER_ID, pb: ORDER_ID}}]}   # explicit mapping
```

`mode`: `all` (confirmed) | `distinct` (experimental). `by`: `name` (default) | `position`; or explicit `columns`. A key stays a key only if every contributing column is a key.

### `output`

```yaml
output:
  from: p2                         # default: the last step
  keys: [ORDER_ID]                 # only what is listed is a key; without `keys` the output has none
  compound_key: [A, B]             # default: keys if several
  representative_key: ORDER_ID
  labels: {CCTR_ID: TXT}             # key -> text column (labelElement + @ObjectModel.text.element)
  order: [ORDER_ID, AMOUNT]        # column order
  dimensions: true                 # isDimension on all non-measure columns (default: true for usage dimension)
  columns:                         # per-column overrides
    AMOUNT: {label: Amount, type: "decimal(17,3)", measure: SUM, unit: CURRENCY}
    TXT: {semantic: "@Semantics.text"}
  hierarchies: [...]               # parent-child hierarchies
  parameters: [...]                # view parameters
  associations: [...]              # text / hierarchy / dimension / foreign key
  dac: [...]                       # data access control
```

Column overrides: `label`, `type`, `semantic` (annotation name, `null` removes it), `measure` (true or aggregation name), `key`, `dimension`, `visible`, `not_null`, `unit`
(column holding the unit), `label_element` (text column of a key).

#### Associations

```yaml
associations:
  - {name: _Text,   target: CostCenterText,      kind: text,      on: {CCTR_ID: CCTR_ID}}
  - {name: _Hier,   target: CostCenterHierarchy, kind: hierarchy, on: {CCTR_ID: CCTR_ID}}
  - {name: _Region, target: RegionDim,           kind: fk,        on: {REGION: REGION}}     # fact -> dimension
```

`kind`: `text` | `hierarchy` | `dimension` (default) | `fk` (foreign key). `on`: `{output column: target column}`. The target must be a source object or a view built earlier
(same file or `uses`). Optional: `label`, `target_type`, `target_label`. The generator writes the association twice (element and `mixin`) plus the editor objects, as DSP does.

#### Hierarchies

```yaml
hierarchies:
  - {name: H_CCTR, label: Cost center tree, parent: PARENT_ID, child: CCTR_ID}
  - {name: H_BY_RESPONSIBLE, label: By responsible, parent: RESPONSIBLE, child: CCTR_ID}      # several per output are fine
```

Use `usage: hierarchy` for a pure hierarchy view; a dimension reaches it through a `kind: hierarchy` association. `hierarchy_with_directory` is passed through raw (untested).

#### Parameters

```yaml
parameters:
  - {name: P_FromDate, label: From date, type: date, default: "2024-01-01"}      # optional: value_help
```

Referenced in filters as `:P_FromDate`. (Parameters are generated after real exports but not confirmed by an import.)

#### Data access control

`dac: [{name, label, principal, source_entity, on: {OUTPUT_COLUMN: CRITERION}, columns: [{name, label, length}]}]` attaches a DAC to the output;
top-level `dac_objects` produce a standalone DAC object. Both are modeled after a description of the format (no raw export of a DAC object was available) and are **untested** - handle authorization artifacts with extra care.

## Cross-space sources

A source that lives in another space needs its space prefix, otherwise the import fails with
`cannot be saved because it depends on following missing objects`:

```yaml
sources:
  fx: {object: FX_RATES, space: SHARED_SPACE}
```

The generator then writes entity `SHARED_SPACE.FX_RATES` with alias `FX_RATES(1)`, a `context` with `crossSpace`, a `kind: context` definition and
`from.ref` with the prefix. The object must be **shared** with the target space in the source space. To avoid forgetting `space:`, keep a project-wide map
`_spaces.yaml` (or `package.spaces`, or the profile's `spaces:`) `{OBJECT: SPACE}`: a missing `space:` is then set automatically (with a hint), a contradicting one is an error.

## Naming checks (optional)

Without a profile nothing is checked. A profile's `naming:` section (or `package.naming`) switches on checks that produce warnings (code N001), never errors:

| Setting | Meaning |
|---|---|
| `view_name_regex` | view names must match (checked without the exposure suffix) |
| `label_regex` | business names must match |
| `exposed_suffix` | views with this suffix get `consumption.external = true` automatically; the checker verifies it |
| `calc_prefixes` | calculated columns should start with one of these (hint) |
| `param_prefix` | view parameters should start with this (hint) |
| `external_names` | regexes of names that are not checked |
| `solution` | free value that conventions may embed in names; also settable as `package.solution` or `--profile name:SOLUTION` |
| `plugin`, `options` | richer conventions: `plugin: <name>` loads the module `dsp_gv.naming_<name>` that provides `check(view, naming)` and reads its settings from `options`. A dotted module path is accepted only with `DSP_GV_ALLOW_MODULE_PLUGINS=1` - a plugin is code, so use only trusted profiles |

See `examples/profiles/example-naming.yaml` and `examples/05_naming_profile.yaml`.
