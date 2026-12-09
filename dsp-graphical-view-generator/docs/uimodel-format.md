# SAP Datasphere graphical views: CSN `definitions` + `editorSettings.<View>.uiModel`

Reference for the file format SAP Datasphere (DSP) uses for **graphical views** when they are exported or imported as CSN/JSON.

## Status of this document

- The format is **not documented by SAP**. This reference was derived from real exports of graphical views, plus a few imports into a live tenant.
- It may change with any DSP release. Properties can be added, renamed or dropped without notice.
- **Always test with a small import first** (one view, then a few) before generating or editing views at scale.
- Anything not observed is marked "not observed / untested - do not generate". Nothing in such a case is guessed. That is guidance for hand-written or own tooling: the tool `dsp_gv` can emit a few of these constructs experimentally (right/full join, union distinct, AVG/MIN/COUNT, other join cardinalities) but always warns that they are untested.

### Evidence levels

| Level | Meaning |
|---|---|
| **confirmed in a live tenant** | The behavior was verified by importing/deploying in a real DSP tenant. |
| **seen in real exports** | Present in genuine DSP exports (not in files produced by a generator), but no negative test exists. |
| **untested** | No example observed. Do not generate; obtain a reference export first (build a minimal view once in the editor, export it, inspect it). |

### Notation

- `uiModel` paths: `contents.<uuid>.<property>`. `<uuid>` is any UUID that is unique within the object; deterministic UUIDv5 values work well for diffable output.
- "Node" = pipeline node (Entity, Projection, Filter, Calculated, Aggregation, Join, Union, Output). "Element" = a column of a node.

### Key findings in short

1. The `uiModel` is a flat UUID object graph. Every node lists all its columns as separate `Element` objects, chained by `successorElement`.
2. DSP appears to regenerate the `query` from the `uiModel` on import; the `uiModel` is authoritative.
3. The numeric `type` codes of Entity nodes are not documented by SAP; they can only be inferred from observations.
4. The semantic usage of a view is expressed in three places (`modelingPattern`, `supportedCapabilities`, `Output.dataCategory`).
5. Several features have never been observed (see section 8).

---

## 1. Overall structure of the CSN file

A file that DSP imports as a **graphical** view has these top-level keys:

| Key | Required | Content |
|---|---|---|
| `definitions` | yes | Map `<technical name>` -> CSN definition (`kind: entity` / `context`). Contains the view itself (`elements`, `query`, annotations). With several objects per file there are several entries; cross-space references add `kind: context` entries. |
| `editorSettings` | **yes, otherwise the view becomes an SQL view** | Map `<View name>` -> `{ "editor": {...}, "uiModel": "<JSON string>" }`. If the entry is missing, DSP imports the view as an SQL view. Deleting this block is a known way to convert a graphical view into an SQL view. |
| `editorData` | no (written back by DSP) | `{<View>: {"editorValidation":[{code,level,message}]}}`: editor validation messages persisted by DSP. |
| `sharing` | no | `{<View>: {"targetSpaces":[...]}}` |
| `releaseContractDefinitions` | no | `{<View>: {releaseContract:{"#":"C1"}, releaseState:{"#":"RELEASED"}, releaseDate}}` |
| `version`, `meta`, `$version` | no | `{"csn":"1.0"}`, `{"creator":"CDS Compiler ..."}`, `"1.0"`. Present only in files from the form-based "CSN/JSON" export; absent in CLI/repository exports. |

**`editorSettings.<View>.editor`** is a small object: `{"lastModifier":"GRAPHICALVIEWBUILDER","default":"GRAPHICALVIEWBUILDER"}`. Some SAP sample-content views have `"lastModifier":"ERMODELER"` (last saved in the E/R modeler); `default` stays `GRAPHICALVIEWBUILDER`.

**`editorSettings.<View>.uiModel`** is a **string** containing JSON (usually single-line; compact separators are fine). Parsed, it has exactly one key: `{"contents": { "<uuid>": {"classDefinition": "...", ...}, ... }}`. All objects sit **flat** in `contents`. References are UUID strings or maps `{uuid: {name}}` (name anchors for readability; DSP checks the keys).

### 1.1 Object graph

```
Model (1)                          output -> Output; nodes{id:{name}} (pipeline nodes + DimensionNodes + DataAccessControls);
 |                                 diagrams{id:{}}; associations{id:{name}}; contexts{..}; types{..}
 |- Output (1)                     type "graphicView"; elements{..}; associations; hierarchies; parameters;
 |                                 compoundKeySequence; viewDataAccessControls
 |- Node (Entity | RenameElements | Filter | CalculatedElements | AggregatedElements | Join | Union)
 |     each: elements{id:{name}}; successorNode -> next node   (Join: leftInput/rightInput feed into it)
 |     each element: classDefinition Element; successorElement -> element in the successorNode
 |- Association / DimensionNode / ElementMapping     (associations of the Output, see 3.10)
 |- commonmodel.*: ParentChildHierarchy, LevelBasedHierarchy, LevelElement, ReferenceEntity, Context,
 |                 SimpleType, DataAccessControl, ViewDataAccessControl, Parameter, Element
 '- ui.Diagram -> symbols{id:{}}; ui.*Symbol (geometry), ui.AssociationSymbol (arrows)
```

The pipeline is a **chain via `successorNode`** (Entity -> ... -> Output). Multi-input nodes (Join, Union) have several predecessors, each pointing at them via `successorNode`. The Output has no `successorNode`. By construction the pipeline is a tree: no forks; every node has exactly one successor.

### 1.2 Consistency invariants (hold in all observed real exports)

1. `successorElement` always lies in the `elements` of the `successorNode` of the owning node.
2. `name` stays identical along the chain in practice. Exceptions: manual union mapping by position, join renaming on name collision, a calculated column that is renamed later. `newName` is the currently visible name.
3. Removed columns (`isRemoved:true`, projections only) have **no** `successorElement`.
4. Every object that appears as a key in an `elements`/`nodes`/`symbols`/`mappings`/`hierarchies`/`associations` map exists as its own object in `contents`. `Model.nodes` lists **all** pipeline nodes (Entity ... Output) **plus** all `DimensionNode` and `DataAccessControl` objects.
5. `Model.nodes`, `Diagram.symbols` and the `elements` maps carry `{"name": <Name>}` or `{}` as value (entity symbols: `{"name":"Entity Symbol N"}`; all other symbols: `{}`). The value is not semantic.
6. Key order inside an object does not matter to DSP. When writing back, DSP uses a fixed order (`classDefinition` first).
7. Timestamps (`modificationDate`, `deploymentDate`): on Entities they are **source metadata** and must match the referenced source object, otherwise DSP reports that the source has changed. On Model/Output they are editor timestamps (`0` is acceptable in generated output; DSP writes real values back).

---

## 2. Classes

### 2.1 `classDefinition` overview

| classDefinition | Meaning |
|---|---|
| `sap.cdw.querybuilder.Element` | Column of a node. Exists once per node and points via `successorElement` to the element in the successor node. See 3.2. |
| `sap.cdw.commonmodel.ElementMapping` | Pair `source` -> `target` (element IDs). Used in Join.mappings, Association.mappings, ViewDataAccessControl.mappings. |
| `sap.cdw.commonmodel.LevelElement` | Level of a level-based hierarchy: `indexOrder` + `element`. |
| `sap.cdw.querybuilder.ui.AssociationSymbol` | Arrow between two symbols (an edge of the pipeline). |
| `sap.cdw.querybuilder.Association` | Association of the Output to a DimensionNode (text, hierarchy, dimension, time). `source` = Output, `target` = DimensionNode, `mappings` -> ElementMapping; optional `initiatedFrom` (name of the counterpart association; probably inherited from a source view - interpretation, not verified). |
| `sap.cdw.querybuilder.DimensionNode` | Target node of an association (the referenced view). Has its own elements (copy of the target columns), `type` (display kind), `dataCategory`. |
| `sap.cdw.querybuilder.Entity` | Source node (table/view/remote table). `type` encodes the kind of source (see 3.1). |
| `sap.cdw.querybuilder.ui.EntitySymbol` | Symbol of an Entity. |
| `sap.cdw.querybuilder.Model` | Root object, exactly one per view. |
| `sap.cdw.querybuilder.Output` | End node of the pipeline (view output). `type` is always `graphicView`. Carries semantic usage, key order, associations, hierarchies, parameters, data access controls. |
| `sap.cdw.querybuilder.ui.Diagram` | Container of the symbols. |
| `sap.cdw.querybuilder.ui.OutputSymbol` | Symbol of the Output. |
| `sap.cdw.commonmodel.LevelBasedHierarchy` | Level-based hierarchy (on a DimensionNode/Entity, e.g. a time dimension): `levels` -> LevelElement. |
| `sap.cdw.querybuilder.RenameElements` | Projection node: rename (`newName`), remove (`isRemoved:true`), column order. |
| `sap.cdw.querybuilder.ui.RenameSymbol` | Symbol of a projection. |
| `sap.cdw.commonmodel.ReferenceEntity` | Reference to entity + column as value help (`ViewParameter.valueHelpDefinition`). |
| `sap.cdw.querybuilder.CalculatedElements` | "Calculated Columns" node. Every element carries `expression` (SQL); pass-through columns have the column name as expression. |
| `sap.cdw.querybuilder.ui.CalculatedSymbol` | Symbol of a calculated-columns node. |
| `sap.cdw.querybuilder.ui.JoinSymbol` | Symbol of a join; `isHidden:true` without `object` is an editor ghost symbol. |
| `sap.cdw.commonmodel.ParentChildHierarchy` | Parent-child hierarchy on the Output (`Output.hierarchies`): `parentElement`/`childElement` -> one Output element each. |
| `sap.cdw.querybuilder.Join` | Join node (two inputs `leftInput`/`rightInput`). Missing `type` = inner. `mappings` -> ElementMapping (join condition, equality). |
| `sap.cdw.querybuilder.Filter` | Filter node. `condition` = SQL condition as text; elements = all columns of the predecessor. |
| `sap.cdw.querybuilder.ui.FilterSymbol` | Symbol of a filter. |
| `sap.cdw.querybuilder.CurrencyValue` | Empty template object without references (currency-conversion value); never observed as referenced. |
| `sap.cdw.querybuilder.ViewParameter` | Input parameter of the view (`Output.parameters`). Mapping to source parameters via `sourceParameter` / `commonmodel.Parameter.targetParameter`; value help via `valueHelpDefinition` -> ReferenceEntity. |
| `sap.cdw.querybuilder.ui.UnionSymbol` | Symbol of a union. |
| `sap.cdw.commonmodel.DataAccessControl` | Data access control (permissions entity) as an object in `Model.nodes`; elements are the criteria columns. |
| `sap.cdw.commonmodel.Element` | Column of a DAC (small variant: name/label/length/index). |
| `sap.cdw.querybuilder.Union` | Union node with any number of inputs; column mapping via `successorElement` of several input elements onto the same union element. `isUnionAll`. |
| `sap.cdw.commonmodel.ViewDataAccessControl` | Application of a DAC to the Output (`Output.viewDataAccessControls`): `view` = Output, `dataAccessControl` = DAC, `mappings` -> ElementMapping (Output column -> DAC column). |
| `sap.cdw.commonmodel.Context` | Space context for cross-space sources: `crossSpace{space,schema}`; Entity points to it via `context`. |
| `sap.cdw.commonmodel.Parameter` | Parameter of an Entity (source), `targetParameter` -> ViewParameter. |
| `sap.cdw.querybuilder.AggregatedElements` | Aggregation node. Elements with `isAggregated` + `defaultAggregation` are measures; all others are grouping columns. `condition` = HAVING (text). |
| `sap.cdw.querybuilder.ui.AggregationSymbol` | Symbol of an aggregation. |
| `sap.cdw.commonmodel.SimpleType` | Named data type (e.g. `abap.lang`), referenced via `Model.types`. |

---

## 3. Rules per node type and object kind

### 3.1 Entity (source node)

`sap.cdw.querybuilder.Entity` - one Entity per source in the pipeline. A source may appear several times (two Entity nodes, each with an `alias`).

Required: `name` (technical name of the source; for cross-space `<SPACE>.<Name>`), `label`, `elements`, `successorNode`, `isPinToMemoryEnabled:false`, `isAllowConsumption:false`, `isHiddenInUi:false`, `modificationDate`, `deploymentDate`, `#objectStatus`.
Source metadata (`modificationDate`, `deploymentDate`, columns, labels, `dataCategory`) comes from the **source object** and must match it (see section 7).

**Type codes** (`type`). The meaning of the numeric codes is not published by SAP; the table records observed correlations with known object kinds. Seen in real exports:

| `type` | Observed kind of source | Typical extra properties |
|---|---|---|
| `3` | View (graphical or SQL), including dimension/fact views without hierarchies, cross-space views | `dataCategory` (`DIMENSION`/`SQLFACT`, if the source has one), `alias`, `context` (cross-space), `isPersistenceExists`, `packageValue` |
| `4` | **Dimension view with hierarchies** (analytical dimension that passes `hierarchies` into the pipeline) | `dataCategory:DIMENSION`, `hierarchies{}`, `alias` |
| `8` | **Generated remote table** ("Generated Table for View"), source via `remote` | `remote{connection,table}`; elements with `nativeDataType` + `allowedExpressions` + `filterEnabled` |
| `9` | **Local table** (including dimension/fact tables and tables with an open-SQL schema) | `dataCategory` (from the table), no `nativeDataType` |
| `35` | View with restricted access (`isRestrictAccess:true`), fact view as source | `isRestrictAccess`, `dataCategory:SQLFACT` |
| *(missing)* | Directly connected remote table, no `type` | `remote{connection,table}` |

Any other code is **not observed / untested - do not generate** (for example shared entities, an analytic model as a source, Intelligent Lookup).

Further Entity properties:

- `remote{connection,table}` (remote).
- `localSchema{schema,table}` (open-SQL schema table).
- `contentOwner` (wrapper tables), `packageValue` (content package).
- `parameters{id:{name}}` -> `commonmodel.Parameter` (the source has input parameters).
- `hierarchies{}` (type 4 and SAP time dimensions), `representativeKey` / `compoundKeySequence` (text sources), `businessDefinitionTags[]`, `businessDefinition`.
- `deltaTable{type:"ACTIVE"}` + `delta{type:{"#":"ACTIVE"}, deltaFromEntities:["<Name>_Delta"]}`: local table with delta capture (active table with delta table). `#objectStatus` can also be `"5"` there.
- `isRestrictAccess`, `isPersistenceExists`, `isDeltaOutboundOn`, `isDeletionVector`, `isOptimizeWrite`.

Entity elements: `name` = column of the source; `successorElement` -> element in the successor. Type-8 elements (remote table) **always** carry `nativeDataType`; type-9 elements **never** do; type-3 elements sometimes do (taken over from remote columns of the source view); remote entities without `type` usually do.

### 3.2 Element (column): rules across node types

Every element is its own object; its owner is the node in whose `elements` it appears.

| Property | Meaning / rule | Required |
|---|---|---|
| `name` | **Internal/original name.** In exports from the UI it stays constant along the chain; for new calculated columns it is a placeholder (`Calculated_1`, `Calculated_2`, ...). After import, if a column is renamed in a projection, DSP writes the new name into `name` of the downstream nodes. Both forms are valid. | yes |
| `newName` | Current visible column name. Becomes the CSN element name of the view (`definitions.<View>.elements.<newName>`). | yes |
| `label` | Column label (`@EndUserText.label`). | yes |
| `length`, `precision`, `scale` | As in CDS: string length in `length` (>0); decimals in `precision`/`scale` (`length:0`); types without lengths (`Date`, `Integer`, ...) all `0`. | yes |
| `dataType` | CDS type **except** `cds.String` (the property is absent for strings): `cds.Decimal`, `cds.Date`, `cds.DecimalFloat`, `cds.Integer64`, `cds.Integer`, `cds.hana.ST_GEOMETRY`, `cds.hana.TINYINT`, `cds.Boolean`, `cds.Binary`, `cds.Timestamp`, `cds.DateTime`, `cds.Time`. | conditional |
| `nativeDataType` | HANA type of the **remote table** (`NVARCHAR`, `DECIMAL`, `VARCHAR`, `BIGINT`, `BOOLEAN`, `SECONDDATE`, `DATE`, `VARBINARY`). CSN: `@DataWarehouse.native.dataType`. Type-8 sources and the nodes downstream of them; also type-3 sources that pass remote columns through (take them from the source export); DSP additionally writes them at the output elements of local chains (see 3.1). | remote only |
| `allowedExpressions` | `[{"#":"EQUAL"},{"#":"BETWEEN"}]`, `[EQUAL,LIKE,BETWEEN]`, `[LIKE,BETWEEN]`: filter capabilities of the remote source. CSN `@DataWarehouse.capabilities.filter.allowedExpressions`. Remote only. | remote only |
| `filterEnabled` | `false` on remote tables. | remote only |
| `isKey`, `isNotNull` | Key / not null; `isKey` almost always comes with `isNotNull`. Key order via `Output.compoundKeySequence`. | optional |
| `isDimension` | Attribute (CSN `@Analytics.dimension:true`); on dimension/text sources and on Outputs of dimensions and facts. | optional |
| `isMeasure`, `defaultAggregation` | Measure: `isMeasure:true` + `defaultAggregation` (`SUM` mostly; `MAX`, `MIN` rarely). CSN `@AnalyticsDetails.measureType:{"#":"BASE"}` + `@Aggregation.default:{"#":"SUM"}`. | optional |
| `isAggregated` | Only in `AggregatedElements`: the element is aggregated there (always with `defaultAggregation`). | optional |
| `isCalculated`, `expression` | `isCalculated:true` on elements that pass through or originate in a Calculated/Aggregation/Join node; `expression` = SQL expression (column name for pass-through; empty `""` for a currency template). **Inherited** by downstream elements (projection, union, output). | optional |
| `simpleCalculation` | `true`: expression created in the simple editor (Calc node). | optional |
| `isRemoved` | **Only in `RenameElements`**: column removed; no `successorElement`. | optional |
| `isVisible` | `false` hides the column in the Output (`@Analytics.hidden:true`). | optional |
| `semanticType` | Semantic annotation: `@Semantics.text`, `.currencyCode`, `.amount.currencyCode`, `.date`, `.calendar.year/yearMonth/month/yearQuarter/dayOfYear/yearWeek`, `.language`, `.unitOfMeasure`, `.quantity.unitOfMeasure`, `.businessDate.from/to`, `.fiscal.year/yearVariant/period/yearPeriod`, `.geoLocation.latitude/longitude`, `.systemDate.createdAt`. CSN: the same annotation with value `true` (binding to a currency/unit column via `unitTypeElement`). | optional |
| `unitTypeElement` | Element ID of the associated currency/unit column; CSN `@Semantics.amount.currencyCode:{"=":"<Column>"}` or `@Semantics.quantity.unitOfMeasure:{"=":...}`. | optional |
| `foreignKey` | **Name of the association** (e.g. `_Region`) that uses this column as a foreign key. CSN `@ObjectModel.foreignKey.association:{"=":"<Assoc>"}`. Also passed through Entity/Projection/Join. | optional |
| `foreignText` | Name of the **text association** (`@ObjectModel.text.association`); on key columns of the dimension. | optional |
| `foreignHierarchy` | Name of an association on a key column that leads to a hierarchy; the CSN mapping is ambiguous (see 6.1). | optional |
| `labelElement` | Element ID of the text column used as caption (CSN `@ObjectModel.text.element:[{"=":"<TextColumn>"}]`). Points to an element **in the same node**. | optional |
| `latitudeElement`, `longitudeElement` | Element IDs for a geo point (calculated, `ST_GEOMFROMTEXT`). | optional |
| `precisionsTable`, `configurationTable`, `prefactorsTable`, `ratesTable`, `notationsTable`, `conversionCodesTable` | Always a block of six with the standard values `SAP.CURRENCY.VIEW.TCURX/TCURV/TCURF/TCURR/TCURN/TCURC` on calculated elements; preparation for currency conversion without an actual conversion being observed (3.13). | optional |
| `indexOrder` | Running position of the column in the node; not necessarily gap-free (e.g. after removals). | recommended |
| `isMeasureBeforeAI`, `isMeasureAI`, `isKeyBeforeAI`, `isKeyAI`, `isNotNullBeforeAI` | Always `false`; a DSP legacy artifact whose meaning is not documented. Write them as `false`, as DSP does. | constant |
| `successorElement` | Element ID in `elements` of the `successorNode`. Absent on the **Output** and on removed elements. | almost always |

### 3.3 RenameElements (projection)

- All input columns are kept as elements; removed ones carry `isRemoved:true` and no `successorElement`.
- Rename: change `newName` (`name` stays or is updated on write-back, see 3.2).
- `_isProjectionNode:false` in all observed cases; `true` is not observed / untested - do not generate.
- Column order: `indexOrder` (position in the **input**; gaps after removals).
- A projection is **not** mandatory: Entity -> Output, Entity -> Calc, etc. occur.

### 3.4 Filter

- `condition` (string) holds the SQL expression with **unqualified column names**, as typed in the editor: `OrderYear >= 2024`, `Year IN ('2024','2025') AND Region = 'EU'`, `Object LIKE 'AB%' AND Version = '000'`. Line breaks (`\n`/`\r\n`) and parentheses occur.
- `elements` = all columns of the predecessor; `successorElement` 1:1.
- A filter sees only the columns of its **direct predecessor** (section 7).
- Parameters in the condition: `ValidFrom <= :P_REFDATE` (text with `:NAME`); in the query `{"ref":["P_REFDATE"],"param":true}`. The parameter must exist as a `ViewParameter` on the Output.

### 3.5 CalculatedElements ("Calculated Columns")

- Every element has `expression` (required) and `isCalculated:true`. Pass-through column: `expression` = column name (`"Region"`). New column: placeholder `name` (`Calculated_N`) + user `newName`/`label` + `expression`.
- Expression syntax: HANA SQL. Column names unquoted or in `"` quotes (required for spaces/special characters and `/NS/...` names). Parameters as `:NAME` (`CASE WHEN Region = :REGION ...`). Strings in `'...'`.
- Constructs seen in real exports: `CASE WHEN`, `CASE <col> WHEN`, `||`, `TO_DECIMAL(x,23,2)`, `TO_INTEGER`, `TO_DATE`, `LEFT`, `RIGHT`, `CONCAT`, `YEAR`, `CURRENT_TIMESTAMP()`, `ST_GeomFromText('POINT(' || lon || ' ' || lat || ')', 4326)`, `IN (...)`. Others (e.g. `CURRENT_DATE`, `ADD_MONTHS`, `TO_VARCHAR`) appear in filter conditions / the query, not as calc expressions.
- Type of the new column: `dataType`/`length`/`precision`/`scale` on the element (plus `nativeDataType` only if derived from a remote source). `simpleCalculation:true` for simple expressions.
- Measures in a calc node: `isMeasure` + `defaultAggregation` on the element.
- Geo point: `latitudeElement` + `longitudeElement` point to the column elements; `dataType:cds.hana.ST_GEOMETRY`.
- Currency template: a column with `expression:""` plus the six-table block - the entry point of the currency-conversion dialog; observed without a filled-in result.

### 3.6 AggregatedElements (aggregation)

- Node: `condition` = HAVING (text; always `""` in real exports; **breaks deployment in DSP**, see section 7 - use a Filter node after the aggregation instead), `name`.
- Elements: measures with `isAggregated:true` + `defaultAggregation` (observed: `SUM`, `MAX`; others not observed / untested - do not generate: AVG, MIN, COUNT, COUNT DISTINCT). All other elements are grouping columns (no `isAggregated`).
- Query result: grouping columns -> `groupBy`; measures -> `{"func":"SUM","args":[{"ref":[...]}],"as":...}` (section 5).
- **At least one aggregated column** is required, otherwise DSP reports an error (section 7).
- The aggregated value becomes a measure in downstream nodes (`isMeasure:true` + `defaultAggregation`), except when a key column is aggregated via `MAX`: then it stays `isKey` and the Output has neither `isMeasure` nor `isAggregated` on it.

### 3.7 Join

- `leftInput`/`rightInput` (node IDs of the two predecessors); `mappings{id:{}}` -> `commonmodel.ElementMapping{source,target}` with `source` = element **of the left input node**, `target` = element **of the right input node** (equality; several mappings = AND).
- `type`: `"left"`, or **missing = inner** (query `join:"inner"`). `right`, `full`, `cross`: not observed / untested - do not generate.
- `leftCardinality`/`rightCardinality`: `"*"`/`"1"` (many-to-exactly-one) when set; otherwise unset. Other cardinalities: not observed / untested.
- `elements` = all columns of both inputs (left first). **Duplicate `newName` values are allowed** (typically the key columns of both sides); a following projection renames or removes (`isRemoved`) them.
- A projection in front of the join is **not** mandatory (Entity/Entity, Join/Entity, Calc/Projection, Join/Projection, Projection/Entity all occur). Mappings always belong to the **elements of the respective input node**.
- Several mappings (AND): query `on:[{ref},"=",{ref},"and",{ref},"=",{ref}]`.

### 3.8 Union

- `isUnionAll:true` in all observed cases; `false` (union distinct) is not observed / untested - do not generate.
- More than two inputs are possible.
- Column mapping: every input element points via `successorElement` to the same union element (in-degree = number of inputs providing the column). Columns delivered by only one input have in-degree 1; the query fills the rest with `{"val":null,"as":...}` (section 5). Different column names are allowed (mapping by position/user); the union element takes the name of the first input.

### 3.9 Output and semantic usage

`Output.type = "graphicView"`. The semantic usage appears in **three places** that must be consistent: `definitions.<V>.@ObjectModel.modelingPattern`, `...supportedCapabilities` and `Output.dataCategory` (plus `consumption.external` / `isAllowConsumption` for "Expose for Consumption"). Combinations seen in real exports:

| Usage | modelingPattern | supportedCapabilities | `consumption.external` | `Output.dataCategory` | `Output.isAllowConsumption` |
|---|---|---|---|---|---|
| Relational | DATA_STRUCTURE | DATA_STRUCTURE | false or true | (absent) | `false` if external is false; absent if true |
| Dimension | ANALYTICAL_DIMENSION | ANALYTICAL_DIMENSION | false or true | DIMENSION | as above |
| Fact (modern) | ANALYTICAL_FACT | DATA_STRUCTURE | false or true | SQLFACT | as above |
| Fact (older variant) | ANALYTICAL_FACT | ANALYTICAL_PROVIDER + ANALYTICAL_FACT (either order) | true | FACT | absent |
| Text | LANGUAGE_DEPENDENT_TEXT | LANGUAGE_DEPENDENT_TEXT | false or true | TEXT | as above |
| Hierarchy (parent-child) | PARENT_CHILD_HIERARCHY_NODE_PROVIDER | PARENT_CHILD_HIERARCHY_NODE_PROVIDER | false | HIERARCHY | `false` |
| Hierarchy with directory | PARENT_CHILD_HIERARCHY_NODE_PROVIDER | PARENT_CHILD_HIERARCHY_NODE_PROVIDER | false | HIERARCHY_WITH_DIRECTORY | `false` |

Reading aid:

- **Relational** = `DATA_STRUCTURE` without `dataCategory`.
- **Hierarchy with directory** uses the **same** `modelingPattern` as the plain parent-child hierarchy, but `Output.dataCategory:HIERARCHY_WITH_DIRECTORY` and `Output.hierarchyWithDirectory[...]` (see 3.14).
- If `consumption.external:true` (Expose for Consumption), `Output.isAllowConsumption` is absent; if `false`, it is `isAllowConsumption:false` (observation).
- An **Analytic Model** is a different object type and has no `uiModel`.

Further Output properties: `isDeltaOutboundOn`, `isDeletionVector`, `isOptimizeWrite`, `isPinToMemoryEnabled`, `isAllowConsumption` (only `false` or absent), `isUseOLAPDBHint:true` (CSN `@Consumption.dbHints:["USE_OLAP_PLAN"]`), `isRestrictAccess`, `partitionExists`/`partitionedColumn`, `businessDefinitionTags`, `releaseState:"RELEASED"`.

`compoundKeySequence{id:{name}}`: key order (element IDs of the Output); CSN `@DataWarehouse.compoundKeySequence:[{"=":"A"},{"=":"B"}]`. `representativeKey`: element ID of the representative key; CSN `@ObjectModel.representativeKey:{"=":"A"}`.

### 3.10 Associations: Association, DimensionNode, ElementMapping

- A fact/dimension Output has `associations{id:{name}}` (identical in `Model.associations`).
- `Association`:
  - `name`: a convention seen in exports is `_` + the first 9 characters of the target name without space/schema prefix, with the last 1-2 characters replaced by a counter on collision; free to choose in practice.
  - `label`: `"<Source> to <Target>"`.
  - `source` = Output ID; `target` = DimensionNode ID (usual) or the Entity ID of a pipeline source (rare).
  - `mappings` -> ElementMapping (Output element -> element of the target); optional `initiatedFrom`.
- `DimensionNode`: a standalone object (not a pipeline node; only in `Model.nodes`) representing the **target**:
  - `name` (technical name; cross-space `<SPACE>.<Name>`), `label`.
  - `type`: `View (Dimension)`, `View (Text)`, `View (Hierarchy with Directory)`, `View (Hierarchy)`, `View`, `Local Table`, `Local Table (Dimension)` (property sometimes absent).
  - `dataCategory`: `DIMENSION`, `TEXT`, `HIERARCHY_WITH_DIRECTORY`, `HIERARCHY` (absent for local tables).
  - Its own `elements` (copy of the target columns; `labelElement`, `foreignText`, `foreignKey` possible).
  - `modificationDate`/`deploymentDate`/`#objectStatus` of the target, `alias`, `context`, `isPersistenceExists`, `representativeKey`/`compoundKeySequence`, `hierarchies`, `hierarchyWithDirectory[]`, `businessDefinitionTags`.
- `hierarchyWithDirectory[]`: `{name,label,recurse{parent:[{"=":...}],child:[{"=":...}]},nodeType{element,list[{value,nodeElement[...]}],leafValue},directory{"=":<Association>}}`.
- Definition side per association: an element `type:"cds.Association"` + `on` + `target` (+ label) AND `query.SELECT.mixin.<Name>` with `on` over `$projection`. **Both** sides are required.
- The foreign-key column gets `foreignKey` (uiModel) / `@ObjectModel.foreignKey.association` (CSN); target columns in the DimensionNode that carry text/hierarchy get `foreignText`/`foreignHierarchy`.
- Time dimension: target `SAP.TIME.VIEW_DIMENSION_DAY|MONTH|...` (with a space context), with `levels` hierarchies (e.g. year-month-day, year-quarter-month-day, year-week-day) - see 3.14.

### 3.11 Parameters

- `ViewParameter` (Output.parameters): `name`, `length`, `precision`, `scale`, `label`, `defaultValue`, `value` (both equal), `dataType` (only `cds.Date`; otherwise string), `valueHelpDefinition` -> `ReferenceEntity{entityName,elementName}`, `sourceParameter` -> `commonmodel.Parameter` (input parameter of the source Entity). CSN: `definitions.<V>.params.<NAME>{@EndUserText.label,type,length,default}`.
- `commonmodel.Parameter` (on Entity.parameters): `name`, `label`, `dataType`, `length`, `targetParameter` -> ViewParameter (passes the view parameter to the source).
- Use in expressions: `:NAME` (Calc), `{"param":...}` (query term, section 5).

### 3.12 Data access control

- Objects: `commonmodel.DataAccessControl` (`sourceEntityName`, `principalElementName`, `name`, `label`, `elements{...}` = criteria columns as `commonmodel.Element`), listed in `Model.nodes`; `commonmodel.ViewDataAccessControl` (`view` = Output, `dataAccessControl`, `mappings`) in `Output.viewDataAccessControls`.
- `ViewDataAccessControl.mappings` -> `ElementMapping{source = Output element, target = DAC element}`.
- The DAC **object itself** is a separate CSN type: `definitions.<DAC>{@DataWarehouse.dataAccessControl.definition{principalElement, sourceEntity, sourceNodeElement, hierarchyEntity{"=":...}?}, kind:entity, @EndUserText.label, @DataWarehouse.businessDefinition.contact, elements{<criterion>}}`. It has **no** `uiModel`; in a graphical view it appears only as `DataAccessControl` + `ViewDataAccessControl`.
- CSN side on the view: `@DataWarehouse.dataAccessControl.usage:[{on:[{ref:[<Column>]},"=",{ref:[<DAC>,<Criterion>]}]}]`.

### 3.13 Currency and units

- Only the **semantic binding** is observed: amount `@Semantics.amount.currencyCode:{"=":"<Column>"}` (uiModel: `semanticType:@Semantics.amount.currencyCode` + `unitTypeElement`), currency column `@Semantics.currencyCode`, quantity `@Semantics.quantity.unitOfMeasure`, unit `@Semantics.unitOfMeasure`.
- `sap.cdw.querybuilder.CurrencyValue`: empty object, never referenced in real exports (`fixedValue` with a currency code occasionally). Purpose unclear.
- A real **currency conversion** (a column with `CURRENCY_CONVERSION(...)`) is not observed / untested - do not generate. Only the standard table block on calc elements is observed.

### 3.14 Hierarchies

- **Parent-child** (`ParentChildHierarchy`, on `Output.hierarchies`): `name`, `label`, `parentElement{id:{name}}`, `childElement{id:{name}}` (Output elements). CSN: `@Hierarchy.parentChild:[{name,label,recurse:{parent:[{"=":"<Column>"}],child:[{"=":"<Column>"}]}}]`. Also available as a separate view with usage `PARENT_CHILD_HIERARCHY_NODE_PROVIDER` (`dataCategory:HIERARCHY`).
- **Level-based** (`LevelBasedHierarchy` + `LevelElement{indexOrder,element}`): attached to `Entity`/`DimensionNode.hierarchies`; CSN `@Hierarchy.leveled:[{name,label,levels:[{element:...}]}]`. Seen on time dimensions and regional dimensions.
- **Hierarchy with directory (separate view)**: `Output.dataCategory:"HIERARCHY_WITH_DIRECTORY"`, **no** `ParentChildHierarchy`/`hierarchies`; instead `Output.hierarchyWithDirectory:[{name:"Hierarchy", label:"...", recurse:{parent:[{"=":"<ParentColumn>"}], child:[{"=":"<ChildColumn>"}]}, nodeType:{element:"<NodeTypeColumn>", list:[{value:"Region", nodeElement:[{"=":"Region"}]}, {value:"Country", nodeElement:[...]}], leafValue:"Country"}, directory:{"=":"<AssociationName>"}}]`. In CSN, `@Hierarchy.parentChild` carries **the same** array; the `directory` association points to the directory dimension (hierarchy-name table); the `Hierarchy` column has `foreignKey` of this association; node columns (e.g. `Region`) can carry further associations. Seen in real exports (SAP content); creating such a view from scratch is untested.
- Hierarchy association: `foreignHierarchy` on the key column + DimensionNode `View (Hierarchy)`.

### 3.15 Other objects

- `commonmodel.Context`: `name`, `label`, `crossSpace{space,schema}`; Entity `context` points to it; `definitions` contains `kind:context` with `@DataWarehouse.space.schema/name`.
- `commonmodel.SimpleType`: `name:"abap.lang"`, `length:1`, `label:"Language key"`; `Model.types{id:{name}}`; element `type` points to it (seen in SAP content).
- `ReferenceEntity`: value help (3.11).

---

## 4. Symbol and layout rules (straight arrows)

Every pipeline node (Entity, Projection, Filter, Calculated, Aggregation, Join, Union, Output) has **exactly one** symbol in `ui.Diagram.symbols`. DimensionNodes and DACs have **no** symbol. Arrows are `ui.AssociationSymbol` objects (one per input edge). Dimensions below were measured on real exports.

### 4.1 Symbol sizes and anchors

| Symbol class | Node | x/y means | Size | Persisted size |
|---|---|---|---|---|
| `EntitySymbol` | Entity | top-left corner | width **160** (occasionally 168), height **40** | `width` (always), `height`/`_height` (rare) |
| `OutputSymbol` | Output | top-left corner | **140 x 40** | `width`, `height` (always) |
| `RenameSymbol`, `FilterSymbol`, `CalculatedSymbol`, `AggregationSymbol`, `JoinSymbol`, `UnionSymbol` | Projection, Filter, Calc, Aggregation, Join, Union | top-left corner | **48 x 32** (not persisted; derived from the arrow offset: arrow start = x + 48) | none |

Center line: Entity/Output `y_center = y + 20`; 48x32 symbols `y_center = y + 16`. The outgoing edge starts at `(x + width, y_center)`; the vertical delta is `0` for all symbol classes (hand-moved symbols deviate slightly).

`font` (`bold 11px "72","72full",Arial,Helvetica,sans-serif`) appears on most 48x32 symbols. Symbols without `font` also come from DSP, so it is not demonstrably required; write it always. `EntitySymbol` additionally carries `name` and `displayName` (`"Entity Symbol N"`, running per view).

### 4.2 Arrows (`AssociationSymbol`)

```
points = "x1,y1 x2,y2"                         if y1 == y2 (straight arrows)
points = "x1,y1 xm,y1 xm,y2 x2,y2"             otherwise, xm = (x1+x2)/2   (bend in the middle)
x1 = source.x + source.width;  y1 = source.y_center
x2 = target.x;                 y2 = target.y + 32 * (i+1) / (n+1)    (n = number of inputs of the target, i = 0-based input index)
contentOffsetX = contentOffsetY = 5  (always)
sourceSymbol = symbol ID of the source, targetSymbol = symbol ID of the target
```

- For targets with **one** input, `n = 1`, so `y2 = target.y + 16` (middle; for the Output `y2 = y + 20`).
- **Multi-input nodes:** Join (two inputs): input 0 at `y + 10.667`, input 1 at `y + 21.333`. Union with 3 inputs: `y + 8 / 16 / 24`; Union with 2 inputs: as Join. `x2 = target.x`.
- The 4-point bend usually lies exactly in the middle; hand-moved bends occur. The mid rule is enough for a generator; DSP accepts any bend.
- **Join inputs** carry an additional `object` = join node ID. Left input: only `object`. Right input: `object` + `"isLeftInput": false`. (`isLeftInput:true` does not occur.) Arrows into Projection/Filter/Calc/Agg/Union/Output carry **no** `object`/`isLeftInput`.
- **Join symbol without object:** besides the real symbols, a `JoinSymbol` with `"isHidden": true` and no `object` (fixed position) sometimes exists. It is an editor artifact; it is not needed and should not be generated.

### 4.3 Grid recommendation (a layout known to be accepted by DSP)

- Column per depth `d` (length of the longest input path): `x = -212 + sum(maxWidth(column k) + 60)` for `k<d`. Real exports use gaps between 50 and 70 (source right edge -> target left edge), hand-placed; 60 is a safe value.
- Row per entity lane: `y_center = lane * 100`; nodes with several inputs sit at the mean of their input lanes. Edges between lanes get the 4-point bend; single inputs on the same lane get the 2-point straight line.
- Output at the far right; the diagram origin is free.
- Not observed / untested: how DSP reacts to missing or geometrically wrong symbols (no negative test). Always generate a symbol for every pipeline node and an arrow for every edge.

---

## 5. Relationship between `uiModel` and `definitions.<View>.query`

### 5.1 Which one is authoritative? (inferred from observed write-backs)

- A CLI/form export contains **both**: `query` (compiled CSN query) and `uiModel` (editor graph). A repository-style export may contain only `uiModel` + `elements`, without `query`.
- **DSP regenerates the `query` on import from the `uiModel`** (seen in real round trips: columns removed in the `uiModel` vanished from the re-exported `query`; a flat generated `SELECT` came back as nested sub-`SELECT`s with table-qualified refs, `"not","in"` as two tokens and `CURRENT_DATE` without `args`).
- Conversely, `uiModel`s of hand-maintained views can be "noisy" (commented-out or orphaned expressions); for such views the compiled `query` is the active truth. For generated views, keep `uiModel` consistent with `query`.
- Recommendation: produce `query` and `uiModel` from the **same intermediate representation**, and write the `query` the way DSP writes it back (5.3). Whether an inconsistent `query` is ignored or rejected on import is not observed / untested.

### 5.2 Basic form of the query

```
SELECT: {
  from: <source>,                      # ref | SELECT subquery with as | join | SET
  columns: [ {ref:[...], key?:true, as?}, {func|xpr|val ..., as} ],
  where?:   [ ... ],                   # CSN expression list (see 5.4)
  groupBy?: [ {ref:[...]}, ... ],
  having?:  [ ... ],                   # HAVING: not observed / untested
  mixin?:   { <AssocName>: {on:[...], target:"<Target>", type:"cds.Association"} }
}
```

The only surface of the view is the **outermost** `SELECT`: its `columns` correspond 1:1 to the Output elements (order = `indexOrder`), `key:true` on key columns, `{"ref":["<Association>"]}` as a column per association, `mixin` = all associations.

### 5.3 Which node produces which query structure (observed patterns)

| uiModel node | Query structure |
|---|---|
| Entity | `from: {"ref":["<EntityName>"]}` (cross-space: full name `<SPACE>.<Name>`; alias via `as` if `alias` is set or the source is used more than once) |
| Projection | Observed to be **folded into the SELECT of the neighboring node**: removed columns are missing from `columns`; rename = `{"ref":[<old>],"as":"<new>"}`. A separate sub-SELECT with `as:"<ProjectionName>"` appears only if the successor is a Join/Union/Aggregation (the sub-SELECT is then an argument). |
| Filter | `where:[...]` in the SELECT of the predecessor (no separate block directly after an Entity/Projection); columns there are **qualified** (`["Source","Year"]`). After a Union: its own SELECT with `where`, `from` = SET with `as:"<UnionName>"`. |
| Calculated Columns | SELECT over the source with `as:"<CalcNodeName>"`; new columns as `{"xpr":[...],"as":...}` / `{"func":...,"as":...}` / `{"val":...,"as":...}`; pass-through columns as `{"ref":[<alias>,<column>]}`; reference to other calc columns in the same node: `{"ref":["$projection","<column>"]}`. The outer SELECT references unqualified. |
| Aggregation | SELECT with `groupBy` (all non-measures) and measures as `{"func":"SUM","args":[{"ref":[...]}],"as":...}`; `as:"<AggregationName>"` on the enclosing sub-SELECT; HAVING -> `having` (not observed). A predecessor with calc columns remains its own sub-SELECT. |
| Join | `from:{"join":"inner"\|"left", "args":[<A>,<B>], "on":[{ref},"=",{ref}, ("and", ...)], "cardinality"?:{"min":1,"max":1}}`; arguments `{"ref":[<Source>],"as":"<Alias>"}` or a sub-SELECT with `as`; the enclosing SELECT carries `as:"<JoinName>"`. Several mappings = `"and"`-chained equalities in `on`; several joins are nested left-deep (`args[0]` is again a `join` object); a filter before the join is a sub-SELECT with `where` and `as:"<FilterName>"`, and join references in `on` use these alias names. `right`/`full`/`cross`: not observed / untested. `cardinality` corresponds to `leftCardinality:"*"` + `rightCardinality:"1"` -> `{"min":1,"max":1}`. |
| Union | `from:{"SET":{"op":"union","all":true,"args":[SELECT,...]},"as":"<UnionName>"}`; each branch SELECT has `columns` in the order of the union elements with `as:<UnionColumnName>`; a column a branch does not provide: `{"val":null,"as":"<Column>"}`. |
| Output | Outermost SELECT (columns, `mixin`), `from` = last sub-SELECT or `ref`. |
| Association | Element `{"type":"cds.Association","on":[{"ref":[<Column>]},"=",{"ref":[<AssocName>,<TargetColumn>]}],"target":"<Target>","@EndUserText.label":"<Label>"}` in `elements` **and** `mixin.<AssocName>.on` over `{"ref":["$projection","<Column>"]}`; multi-column = `"and"`. |
| Parameter | `params.<NAME>{@EndUserText.label,type,length,default?,@Consumption.valueHelpDefinition[{entity:{name,element}}]}`; used in `columns`/`where` as `{"ref":["<NAME>"],"param":true}`; in a calc `expression` text as `:NAME`. |
| DAC | `@DataWarehouse.dataAccessControl.usage:[{"on":[{"ref":[<Column>]},"=",{"ref":[<DAC>,<Criterion>]}],"target":"<DAC>"}]` (definition level) |

Qualification of column references (observed, not a complete rule set): the `columns` of the **outermost** SELECT (Output) are unqualified (`{"ref":["Year"]}`), even when `from` is directly a `ref` source. Inner SELECTs over `ref`/`join` (Calculated, Join, Aggregation) qualify with the alias of the source (`["Orders","Region"]`, `["Calculated Columns 2","OrderYear"]`); `where` is qualified. DSP's exact folding algorithm (when a projection/filter/calc merges into one SELECT) is **not documented**; the table only records observations. For a generator: verify with a round trip against DSP's write-back instead of re-implementing the folding, as long as DSP regenerates the query anyway.

### 5.4 Expression notation (`where`, `expression`) -> CSN AST

| Text in the uiModel (`condition`/`expression`) | CSN in `query` |
|---|---|
| `Year IN ('2024','2025')` | `[{"ref":[<Source>,"Year"]},"in",{"list":[{"val":"2024"},{"val":"2025"}]}]` |
| `A = '00' and B ...` | Flat tokens: `{ref},"=",{val},"and",{ref}...` (AND/OR lowercase) |
| `(X LIKE 'K%' OR Y LIKE 'L%')` | `{"xpr":[{ref},"like",{val},"or",{ref},"like",{val}]}` as **one** term |
| `X IS NOT NULL` | `{ref},"is","not","null"` |
| `X NOT IN (...)` | `{ref},"not","in",{list}` (DSP writes two tokens; a generator emitting `"not in"` as one token gets normalized) |
| `OrderYear >= 2024` | `{ref},">=",{"val":2024}` (a number stays a number) |
| `CASE WHEN ... THEN ... ELSE ... END` | `{"xpr":["case","when",{ref},"=",{val},"then",{ref},"else",{val},"end"],"as":...}`; `CASE x WHEN ...` -> `["case",{ref},"when",{val},"then",...]` |
| `A \|\| B` | `{"xpr":[{ref},"||",{ref}]}` |
| `LEFT(X,4)`, `TO_DATE(...)`, `TO_DECIMAL(x,23,2)` | `{"func":"LEFT","args":[{ref},{"val":4}]}` (function names uppercase; nestable inside `xpr`) |
| `CURRENT_DATE`, `CURRENT_TIMESTAMP()` | `{"func":"CURRENT_DATE"}` / `{"func":"CURRENT_TIMESTAMP"}` (**without** `args` for zero-arity functions in DSP exports; a generated `"args":[]` is normalized by DSP) |
| `'Actual'` | `{"val":"Actual","as":...}`; NULL: `{"val":null}` |
| `:NAME` | `{"ref":["NAME"],"param":true}` |
| Reference to another calc column in the same node | `{"ref":["$projection","<Column>"]}` |
| Column with spaces/special characters or `/NS/..` | `"Net amount in EUR"`, `"/NS/FIELD"` (only `ref` elements; no quoting inside the JSON) |

Observed in real exports: query keys `from`/`columns`, `mixin`, `where`, `groupBy`; **no** `having`, `orderBy`, `limit`, `distinct`; set operation only `union all`; join only `inner` and `left`; column terms `ref`, `val`, `func`, `xpr`, `param`. Functions seen: `TO_DATE`, `TO_DECIMAL`, `TO_INTEGER`, `TO_VARCHAR`, `CONCAT`, `LEFT`, `RIGHT`, `YEAR`, `ADD_MONTHS`, `CURRENT_DATE`, `CURRENT_TIMESTAMP`, `ST_GEOMFROMTEXT`, `SUM`, `MAX`.

Not observed / untested - do not generate: subqueries (`EXISTS`, `IN (SELECT ...)`), `BETWEEN`, window functions, `ORDER BY`/`LIMIT`.

---

## 6. Annotations per semantic usage

### 6.1 Mapping uiModel element -> CSN element annotation

Derived by comparing each Output element in the `uiModel` with `definitions.<View>.elements.<newName>`:

| uiModel property (Output element) | CSN element annotation | Reliability |
|---|---|---|
| `newName` | key in `elements` | always |
| `label` | `@EndUserText.label` | always |
| `dataType` (absent = string) | `type` (`cds.String`, `cds.Decimal`, ...) | always |
| `length`, `precision`, `scale` | `length` / `precision`+`scale` (only if >0) | practically always |
| `isKey` | `key:true` (+ `notNull:true`) | always |
| `isNotNull` | `notNull:true` | always |
| `isDimension` | `@Analytics.dimension:true` | always |
| `isMeasure` + `defaultAggregation` | `@AnalyticsDetails.measureType:{"#":"BASE"}` + `@Aggregation.default:{"#":"SUM"}` | always |
| `foreignKey` (association name) | `@ObjectModel.foreignKey.association:{"=":"<Name>"}` | usually (the rest ambiguous) |
| `foreignText` | `@ObjectModel.text.association:{"=":"<Name>"}` | always |
| `foreignHierarchy` | `@ObjectModel.hierarchy.association:{"=":"<Name>"}` in some cases, `@ObjectModel.text.association` in others - **mapping ambiguous**; it occurs only on key columns that also carry text/hierarchy associations | inferred |
| `labelElement` | `@ObjectModel.text.element:[{"=":"<TextColumn>"}]` | always |
| `semanticType` `@Semantics.X` | `@Semantics.X:true` (currency/unit with `{"=":"<Column>"}`) | always |
| `unitTypeElement` | `@Semantics.amount.currencyCode:{"=":...}` / `@Semantics.quantity.unitOfMeasure:{"=":...}` | usually |
| `isVisible:false` | `@Analytics.hidden:true` | always |
| `nativeDataType` | `@DataWarehouse.native.dataType` | always |
| `allowedExpressions` | `@DataWarehouse.capabilities.filter.allowedExpressions` | always |
| Geo (`ST_GEOMETRY`) | `type:cds.hana.ST_GEOMETRY`, `@DataWarehouse.spatial.resultOnError`, `srid` | always |
| Association (uiModel `Association`) | element `{"type":"cds.Association","on":[...],"target":"...","@EndUserText.label":...}` + `mixin` | see 3.10 |

### 6.2 Annotations per semantic usage (definition level and element level)

| Usage | Definition level (required) | Definition level (optional) | Typical element annotations |
|---|---|---|---|
| **Relational** | `kind:entity`, `@EndUserText.label`, `@ObjectModel.modelingPattern:{"#":"DATA_STRUCTURE"}`, `@ObjectModel.supportedCapabilities:[{"#":"DATA_STRUCTURE"}]`, `@DataWarehouse.consumption.external:false`, `elements`, `query`, `_meta.dependencies.folderAssignment` | `@DataWarehouse.comment`, `@Consumption.dbHints` | `type`, `length`/`precision`/`scale`, `key`, `notNull`, `@DataWarehouse.native.dataType`, `@DataWarehouse.capabilities.filter.allowedExpressions` (remote only) |
| **Dimension** | as above with `ANALYTICAL_DIMENSION`; expose flag `@DataWarehouse.consumption.external` | `@ObjectModel.representativeKey:{"=":...}` + `@DataWarehouse.compoundKeySequence:[...]` (time/text dependent), `@Hierarchy.parentChild[]`, `@Hierarchy.leveled[]`, `@DataWarehouse.businessDefinition.tags`, `params` | `@Analytics.dimension:true`, `@ObjectModel.text.association` / `.text.element`, `@ObjectModel.hierarchy.association`, `@Semantics.text`, `@Semantics.language`, `@Semantics.businessDate.from/to`, calendar annotations, `@Analytics.hidden` |
| **Text** (`LANGUAGE_DEPENDENT_TEXT`) | as above; `@DataWarehouse.consumption.external` always present in observed exports | `@ObjectModel.representativeKey`, `@DataWarehouse.compoundKeySequence` | language column `@Semantics.language`, text column `@Semantics.text`, `@Semantics.businessDate.from/to`, keys with `@ObjectModel.text.element` |
| **Hierarchy** (parent-child node provider) | `PARENT_CHILD_HIERARCHY_NODE_PROVIDER` | `@Hierarchy.parentChild[{name,label,recurse}]` | parent/child columns as keys |
| **Fact** | `ANALYTICAL_FACT` | `params`, `@DataWarehouse.dataAccessControl.usage[]`, `@Consumption.dbHints`, sharing/release (`sharing`, `releaseContractDefinitions`) | `@ObjectModel.foreignKey.association`, `@AnalyticsDetails.measureType:{"#":"BASE"}` + `@Aggregation.default:{"#":"SUM"}`, `@Semantics.amount.currencyCode`, `@Semantics.currencyCode`, `@Semantics.quantity.unitOfMeasure`, association elements with `type:cds.Association` |
| **Hierarchy with directory** | seen only on SAP content views (definition side); creating one from scratch is untested - do not generate | - | - |
| **Analytic Model** | separate object (no uiModel); not covered by this document | - | - |

### 6.3 Enum values (observed)

- `@ObjectModel.modelingPattern.#` / `supportedCapabilities[].#`: `DATA_STRUCTURE`, `ANALYTICAL_DIMENSION`, `ANALYTICAL_FACT`, `LANGUAGE_DEPENDENT_TEXT`, `PARENT_CHILD_HIERARCHY_NODE_PROVIDER`. SAP's public CSN interoperability specification additionally knows `ANALYTICAL_CUBE` and `ANALYTICAL_QUERY`, which do not occur in graphical views.
- `@AnalyticsDetails.measureType.#`: `BASE`. Other values (such as `RESTRICTION`/`CALCULATION`, which occur on analytic-model measures) are not observed in graphical views.
- `@Aggregation.default.#`: `SUM`, `MAX`, `MIN` (the latter two rarely).

---

## 7. Known traps and DSP messages

Evidence column: **live** = confirmed in a live tenant; **exports** = seen in real exports; **inferred** = consistent with observations, not confirmed.

| # | Trap / message | Cause and rule | Evidence |
|---|---|---|---|
| 1 | View opens as an **SQL view** instead of graphical | `editorSettings.<View>.{editor,uiModel}` is missing or empty. `definitions.query` alone is not enough. | live |
| 2 | Message that the source has changed / source update when opening or deploying | An Entity node does not match the real source object: columns, labels, data types, `modificationDate`/`deploymentDate`. Take source metadata **exactly from a real export of the source** (the form-based "CSN/JSON" export with several objects provides it). | live |
| 3 | Error with a local table/view as a source | An Entity of type 3 (view) or 9 (local table) must **not** carry `nativeDataType`/`allowedExpressions` on its elements; those belong only on remote tables (type 8). For type-3 sources that themselves pass remote columns through, DSP takes the native types from the source export - copy only from the real export, never invent. | live |
| 4 | Filter condition: unknown column | A filter sees **only the columns of its direct predecessor**. To filter on a column that is removed afterwards: Projection 1 (all columns) -> Filter -> Projection 2 (`isRemoved:true` / rename). | live |
| 5 | Aggregation error: needs an aggregated column | `AggregatedElements` requires at least one element with `isAggregated:true` + `defaultAggregation`; all other columns are grouping. Pure grouping (as a DISTINCT substitute) is not allowed. A workaround seen: `MAX` on an additional column. | live |
| 6 | Warning "exactly one key attribute with Text/Association" on text views | Text entity (`LANGUAGE_DEPENDENT_TEXT`): set `@ObjectModel.text.element` + `labelElement` on the key; exactly one key attribute refers via a text association. | live |
| 7 | Warning "should not associate more than one text entity" | Only **one** text association per dimension (`@ObjectModel.text.association`); further texts as text columns. | exports |
| 8 | Ghost or wrong association | An association must exist in `definitions` **twice** (as an element `type: cds.Association` and as a `mixin` with `on` over `$projection`), and in the uiModel as `Association` + `DimensionNode` + `ElementMapping`. If one side is missing, a ghost association remains. | live |
| 9 | Join mapping points at wrong elements | `ElementMapping.source/target` must point at the **elements of the input nodes** (with a preceding projection: that projection's element), not at elements further upstream. | live |
| 10 | Import of several dependent objects | Several objects in **one** CSN are possible; DSP resolves dependencies inside the file. Dependent SQL views already in the tenant can block overwriting. | live |
| 11 | `editorValidation` codes in the export (`editorData`) | Editor errors persisted by DSP (level `Error`), e.g. `NOT_DELETE_IN_USE\|csn.query.column`, `NOT_DELETE_IN_USE\|csn.query.join.expression`, `MISSING_DEPENDENCY\|csn.query.column`. Form: `<rule>\|<CSN path of the query>`. The views are still exportable. Cause not conclusively established (presumably a column/object that the query refers to was deleted in the model or is missing). | exports / inferred |
| 12 | Deployment error `"csn.query.column" is not valid JSON` | Reported by the community when the query contains an invalid column structure. No details about the uiModel. | inferred |
| 13 | DSP **rewrites `query`** on import | The query written back differs from the imported one and mirrors the **uiModel** (nested `SELECT ... as "Aggregation 1"`, table-qualified refs, `"not","in"` split, `CURRENT_DATE` without `args`). The uiModel is authoritative; the `query` must be consistent but is regenerated. | exports / inferred |
| 14 | `definitions.<View>._meta.dependencies.folderAssignment` | `null` when generating (no folder); DSP writes back `Folder_<RANDOM>`. Harmless. | exports |
| 15 | Cross-space references | Entity name `<SPACE>.<Object>` + `context` (reference to `commonmodel.Context` with `crossSpace{space,schema}`) + `alias`; `definitions` additionally contains a `kind:context` entry `<SPACE>` with `@DataWarehouse.space.schema/name`. | live |
| 16 | Import error `The object X cannot be saved because it depends on following missing objects: <Source>, <Source>#<Column>...` | A source from **another space** referenced without the space prefix (`"ref": ["X"]` instead of `["<SPACE>.X"]`). Correct: a cross-space Entity as in 15. | live |
| 17 | Deploy error `The view ... could not be deployed as the CSN compilation resulted in an invalid SQL.` | A `condition` (HAVING) on the aggregation node. DSP cannot compile it. Pattern that works: a Filter node **after** the aggregation. | live |

---

## 8. Coverage: what has been verified

Evidence levels as defined at the top. "Do not generate" for anything untested: build a minimal view once in the editor, export it (CLI `datasphere objects views read` or the form export), and inspect it first.

### Confirmed in a live tenant (imported/deployed)

- Graphical view requires the `editorSettings` block; without it the view becomes an SQL view.
- Entity source metadata must match the real source object (timestamps, columns, labels, types).
- Cross-space sources (`context`, space-qualified entity name, `kind:context` definition).
- Associations: both the element side and the `mixin` side, plus `Association`/`DimensionNode`/`ElementMapping` in the uiModel.
- Join mappings pointing at the elements of the input nodes.
- Filter after projection pattern; aggregation needs at least one aggregated column; HAVING on the aggregation node does not compile (use a downstream filter).
- Multiple dependent objects in one CSN file.

### Seen in real exports

- Sources: view (type 3), dimension view with hierarchies (type 4), generated remote table (type 8), local table (type 9), restricted-access view (type 35), directly connected remote table (no type), open-SQL schema table, cross-space sources, sources with parameters, multiple aliases of the same source, delta-capture tables.
- Nodes: projection (rename, remove), filter (including `IN`, `LIKE`, parameters), calculated columns (CASE, functions, parameters, geo points), join inner and left (single and multiple mappings, many-to-exactly-one cardinality), union all (several inputs), aggregation with `SUM` and `MAX`.
- Semantic usages: relational, dimension, fact (modern and older variant), text, parent-child hierarchy, hierarchy with directory (SAP content).
- Associations: dimension, text, hierarchy, hierarchy with directory, multi-column, target = pipeline entity, time dimension; parent-child and level-based hierarchies.
- View parameters (with and without value help), data access controls (the editor objects and the usage annotation on the view; a standalone DAC object only as a description, no raw export), measure `BASE`, the six-table currency block, geo columns, simple types, partitioning properties, `dbHints`, release contracts, sharing, persisted editor validation messages.

### Untested - do not generate

- Join `right`, `full`, `cross`; join cardinalities other than many-to-exactly-one; joins on calculated expressions.
- Union distinct; union with parameters; union column mapping other than by position/name.
- Aggregation functions in the aggregation node other than `SUM`/`MAX` (AVG, MIN, COUNT, COUNT DISTINCT, STDDEV); HAVING.
- Currency or unit conversion as a column in the view (only the semantic binding and the template table block are observed).
- Creating a "hierarchy with directory" view from scratch; time-dependent dimensions/hierarchies as a type.
- Query features: `orderBy`, `limit`, `distinct`, subqueries, window functions, `BETWEEN`.
- Persistence/replication annotations on the definition (`@DataWarehouse.persistence*`); delta capture as a property of the view (observed only as an Entity property of a source table).
- Entity type codes other than 3/4/8/9/35/missing; shared entities; analytic model as a source; Intelligent Lookup; table-function sources; top-N/limit/distinct nodes; `_isProjectionNode:true`.
- Behavior of DSP when symbols are missing or geometrically wrong; behavior of DSP when `query` and `uiModel` are inconsistent.
- Graphical transformation flows (a separate `uiModel`, not covered here) and analytic models (a separate format, `businessLayerDefinitions`, not covered here).
