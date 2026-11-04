# SAC — The Story Storage Format (reverse-engineered)

> How a SAC story is stored and what it takes to read, patch and **generate** one through the
> internal FPA layer. Derived from a static analysis of a large corpus of story dumps (two independent analyses
> reconciled), then tested live: a complete multi-page story with live-model charts, tables,
> calculations, thresholds, navigation, scripts and a custom widget was generated from a declarative
> page specification with no UI authoring. Release observed: 2026.15–2026.21.
> Unsupported, undocumented, changes without notice — see `../datasphere-sac-field-guide/SAC_APIS.md` §6 and
> `SAC_HEADLESS_ACCESS.md`. Field notes, no customer-specific information.
>
> Tags: **[observed]** live on a tenant · **[corpus]** seen in the dumps, not tested · **[hypothesis]**.
> Corpus statistics are given only as orders of magnitude.

## 0. TL;DR

- A story is a **resource envelope** around an **ordered entity graph**:
  `cdata.contentOptimized.entities[]` (optimized stories) or `cdata.content.entities[]` (classic).
  Exactly one entity of type `story` (index 0) is the document proper — pages, layouts, widget
  instances, filters, caches. Everything else (widget payloads, datasets, calculations, the
  script/app entity) hangs off it by id.
- **Read:** `contentlib getContent {resourceId}` → `cdata`. `objectmgr readObject` returns the same
  definition without resource fields. Use one view, never mix them.
- **Write:** `startEdit` → `updateContent {resourceId, name, description, cdata}` → `stopEdit`, with
  **`cdata` exactly as returned by `getContent`** (only entity fields edited inside it). No
  `updateOpt`, `ignoreVersion` or `contentSize` needed for an optimized story. ⚠️ Sending the inner
  object (`cdata = cdata.contentOptimized`) → `500 DASHBOARD_CONTENT_INVALID` — a nesting error that
  reads like "the story is not writable". **Only on a copy with a scratch prefix**, after a fresh
  `getContent` saved as a timestamped backup; read back and diff afterwards, with no editor tab open on
  the story (write cycle: `VERIFICATION_LOOPS.md` §1).
- **Create works headless** (§8), contrary to what an early "no create verb" test suggested (those
  `ILLEGAL_OPERATION` answers came from wrong payloads/resource types).
- **The server validates almost nothing it stores** (§9). A story that saves with `200` can still fail to
  load, and a story that loads can silently show nothing. Rendering is the only test.
- **Ids live in separate namespaces** (§2). Never do a blind string replace over the whole JSON.
- State is stored **several times** (binding → query model → persisted request → persisted metadata
  → dataset snapshot). Which copies SAC needs is in §5.

## 1. Envelope and layers

| Layer | Role |
|---|---|
| Resource row (name, description, parent, `updateCounter`, rights) | managed by the content library, not part of the JSON |
| `cdata` | `{storyId, title, description, isOptimizedEnabled, tiles:[], isSample, isTemporary, contentOptimized \| content, [contentBackup], [composites]}` |
| `contentOptimized` | `version`, `entities[]`, `optimizedDesignEnabled`, … |
| `contentBackup` | pre-migration classic copy of a migrated story — leave alone |
| `composites[]` | embedded copies of composite stories the story uses — leave alone |

- `isOptimizedEnabled` matches the branch: `true` for optimized, `false` for classic. One branch
  per story.
- Schema versions follow the SAC release of the last save (`contentOptimized.version` e.g. 4.24 ↔
  2026.x); several schema versions can coexist on one tenant. `metadata.version` (edit revision) is
  unrelated to the schema `version`. Don't set counters or versions by hand; the server assigns them.
- **Story kinds:** plain optimized story; `TEMPLATE` and `COMPOSITE` (resource subtype, same format
  plus markers); `INSIGHT` (a Data-Analyzer document in classic dialect — `docType:"QueryBuilder"`,
  not really a story); classic stories (`content`, dialect v2.x). Conversion classic → optimized is
  **not** a rename of `content` to `contentOptimized`.
- Apps: **an analytic application is not a separate resource type** — it is a story whose `@app`
  entity has non-empty `scriptObjects`/events.
- ⚠️ **Dumps contain secrets.** Dumps *can* contain credentials: API-key literals in script-object
  source, handlers or variable defaults, and tokens in custom-widget properties (the rule for authors: `../datasphere-sac-field-guide/SAC_SCRIPTING.md` §12 item 10). Treat story dumps as sensitive, redact values at credential paths before sharing or
  using a story as a generator template, and rotate real keys. Don't delete every `*Token*` key —
  filter tokens, permission tokens and UI vocabulary are full of that word.

## 2. Entities and ids

- Entities are a flat, ordered array. Optimized: `story` (index 0), then the `@app` entity (index 1,
  no `type`, id `<storyEntityId>:application` — note `:application`, not `:app`). Singletons derive
  their id from the story entity's uuid: `<sid>:application`, `:fieldSelection`, `:calculation`,
  `:datasetlink`, `:variablelink`.
- The story entity's uuid is **not unique across stories** (SAC's default for new stories recurs in
  most of them): ids are document-local.
- Widget, page, layout, filter and entity ids are lowercase UUIDv4, except dataset ids (structured
  strings, §5) and singletons.
- **Instance ids** (script/runtime namespace) are **JSON arrays of one-key objects, serialized as a
  string**: `[{"story":"storyID"},{"panel":"<uuid>"}]`, `[{"appPage":"<uuid>"}]`,
  `[{"datasetId":"…"},{"dimensionId":"…"},{"hierarchyId":"…"}]`. They stay **strings**; **key order is part
  of the id**. Prefix tokens include `story, panel, text, viz2, table, table2, button, dropdownBox,
  PageInputControlWidget, uqm, appPage, popup, timer, scriptObject, planningSequenceGadget,
  multiActionGadget, datasetId, dimensionId, hierarchyId, measureId, calculationId, fieldSelectionId`.
  Table tokens: `table` = dynamic table widget, `table2` = table widget; text widgets use `text`,
  not `textWidget`.
- At least six namespaces: story resource, entity, page, page-widget instance, layout/section, and the
  UQM/UDM composite ids. A generator needs a symbol table, not string replacement.
- Millions of JSON-in-string values exist in a corpus (query-model strings, placeholder mappings,
  composite ids): when editing, parse and re-serialize, and keep them strings.

### Referential integrity (what the server tolerates)

Layout `widgets[].widgetId` → page-widget id (**not** the entity id); page-widget
`definition.entityId` → entity; entity `datasets[]` → dataset entity; container `layoutIds[]` → layouts
of the same page. The corpus itself contains dangling references, `null` holes in `layouts[]`/`widgets[]`
(sparse-array serialization), orphaned payload entities and unresolved root layout ids — the server
**does not validate references**; the client does, at load time (§9).

## 3. Pages, layouts, widgets

```
page = { id, title, hidden, applyThemeSettings, definition:{type:"CANVAS"|"RESPONSIVE", layoutId, …},
         content:{ version:"2.0", layouts[], widgets[], filters[], uqmPageFilters, uqmScopedPageGroups, … } }
layout.definition.page = { definition:{type,width,height,layoutType:FLOW|GRID|RESPONSIVE},
                           sections:[{sectionId, definition{x,y,width,height,…}, widgets:[{widgetId,definition{x,y,…}}]}] }
page-widget = { id, class:"sap.fpa.ui…Widget", definition:{entityId, …class-specific…}, themeClasses:[], … }
```
- **Geometry lives in the layout** (`x,y,width,height`), not in the widget.
- Container widgets (panel, flow panel, grid lane, responsive container, tab strip, page book,
  composite) point to further layouts of the same page via `layoutIds[]`; about half of all pages are
  such trees.
- Where the payload lives differs per class:
  - **Text:** the HTML is in `widget.definition.text`; the entity is a stub.
  - **Chart (`VizWidget`):** everything is in `widget.definition.vizDefinition{type, properties,
    bindings[], filters[], ffQuery, initialUQMExternalState, userPreferences, …}`; the `visualization.viz`
    entity is a placeholder stub.
  - **Tables:** the widget carries a small `tableDefinition`; the table itself is in the **entity**
    (`data.content{version:1.5, columns, rows, segments[{dataRegion…}], styleLib, adhocStyleRules}`).
  - **Buttons / app widgets:** styling in the entity, handlers in the `@app` entity (§7).
- Widget class → entity type is 1:1 (text, panel, viz, pictogram/shape, image, placeholder, input
  control, dynamic/static table, button, data-action trigger, multi-action trigger, containers,
  composite, dropdown/input/list/…, header, filter line, geo, tab strip, page book, value-driver tree
  `planningFlow`, custom widgets `sdk_<id>__<major>`).
- `vizDefinition.type` values seen: `metric` (numeric point), `barcolumn`, `stackedbar`, `waterfall`,
  `line`, `timeseries`, `combbcl`, `heatmap`, `donut`, `pie`, `radar`, `scatterplot`, `area`,
  `histogram`, `treemap`, `marimekko`, `bubble`. ⚠️ There is **no `bar` type** ("e is not a
  constructor"): horizontal bars are `barcolumn` with `userPreferences.general.orientation:"horizontal"`
  **and** `properties.general.inverted:true`.

## 4. Data binding

### 4.1 Datasets and live models

Dataset ids are structured strings:
`planning:[<TENANT_SCHEMA>][][/<pkg>.<modelId>/<modelId>_qs]` (a model stored in SAC) and
`view:[_SYS_BIC][<pkg>.<modelId>][<modelId>]` (live/remote or HANA view). `dataset.data.modelId`,
`packageName` and the URI are **independent persisted identifiers** — not convertible into each other.

The binding hop (`DataSource` blocks in every table/query): `{cubeId, queryId:<datasetId>, EPMModel,
querySource, schemaName, packageName, isRemote, systemName, remoteObjectType, remoteObjectName,
remoteSchemaName, …}`. Reading it: `remoteObjectType` `COLUMNTABLE` = a model acquired into SAC;
`InAModel` + the Datasphere connection name = **a live Datasphere analytic model** (`remoteObjectName` =
the model, `remoteSchemaName` = the space); `query` = live BW/S4 query. **A live connection is always a
local CUBE proxy plus a remote pointer.**

### 4.2 Adding a live Datasphere model to a generated story [observed]

```
GET  fpa/modelUtil?request={"action":"getShortUuid"}               → {"guid":"C…"}      (cube id)
POST contentlib createContent {parentResId:<storyId>, resourceType:"CUBE", resourceSubtype:"ANALYTIC",
        resourceId:<guid>, name, description, createOpt:{}, allowAuthOverride:true,
        cdata:"{id:'<pkg>.<guid>:<guid>', parentResourceId, type:'Analytic', mode:'integrated',
                isEmbedded:true, sources:[{connectionName:'<DSP_CONNECTION>', objectName:<analytic model>,
                objectType:'InAModel', packageName:null, schemaName:<space>}]}"}
```
then a `dataset` entity with id `view:[_SYS_BIC][<pkg>.<guid>][<guid>]` (clone an existing one, drop
`originalViewInfo`/the metadata snapshot) plus a `datasetAlias`. ⚠️ **Without the CUBE object the
dataset saves with `200` and every query fails** ("Can't read the view _SYS_BIC:…"). The connection
name, package and space are tenant-specific — copy them from an existing story's dataset on that tenant,
never from another tenant. Model metadata and numbers can be read live over InA from a browser tab
(`SAC_HEADLESS_ACCESS.md` §7).

### 4.3 Field references

Feeds and filters reference fields by instance-id strings. Shapes: `datasetId/dimensionId/measureId`,
`+hierarchyId`, `calculationId`, `fieldSelectionId`, `{measureNames:[…]}`. For **planning models** the
account/measure dimension is addressed like any dimension
(`{dimensionId:"Account"},{hierarchyId:"parentId"},{measureId:"[Account].[parentId].&[Income]"}`;
`CustomDimensionN` is the measure structure); time members use MDX unique names
(`[Date].[YQM].&[202401]`). The `…[ID:_MEMBER_KEY]_<model>` dimension ids are the BW/HANA-live style.
`story.data.uqmDatasetAliasMap` and `datasetAlias` give display aliases used in formulas.

### 4.4 Filters, input controls

- Page input controls: `page.content.uqmPageFilters[]` (`schemaType` `IC_MEMBER|IC_RANGE|IC_COMPLEX`,
  `icElementStringId`, `extendedSelection.targetEntity`, `lovInfo.selectionType` single/multiple, …),
  story filters `story.data.uqmStoryFilters[]`. A filter is stored **three ways** (authoring state,
  target identity, execution state) — edit all three.
- ⚠️ **A page filter needs its three parts or it does nothing.** (1) the `uqmPageFilters` entry,
  (2) a group in `uqmScopedPageGroups {driverId:<icElementStringId>, members:[{storeEntityType:'table2'|'viz2', id:<widgetId>}]}`,
  (3) a `UQMInputControlWidget {datasets, entityId, icElementStringId, mode:'small'}` with its
  `uqmInputControl` entity. Without the widget the filter is neither shown **nor applied** (the table
  showed all data mixed). Single selection without "All": `display.selectAllOptionHidden:true`,
  `extendedSelection.isAllowReset:false`. Show "ID and description" with `lovInfo.displayAs:'3'`.
  The server builds the control's list-of-values query itself.
- Widget-local filters: chart `vizDefinition.filters[]`; table `dataRegion.filterDefinitions[]`
  (`unifiedFilter{type:"Member", entityId:[{id, type:"dimension", parentKey:{id:<datasetId>}}], filters:[{answers:[{function:"IN", arguments:[[…]]}]}]}`),
  mirrored in `filterICElements[]` / `filterInstanceIds[]`.
- ⚠️ A multi-select filter on an attribute (rather than a key) of a live model can fail in InA
  ("a single element must be filtered") — avoid restricted measures with multi-selection on such attributes.
- Page filter and widget filter on the same dimension are **intersected**; there is no invisible
  "implicit all". Placeholder rows that carry a dummy key (`#`) disappear when a concrete value is
  selected on that dimension — put the dimension of the placeholder into the data instead of relying
  on a filter.
- Variables/prompts: `dataset.data.promptValues.variables[]`, `story.data.uqmVariables{…}`,
  `variableSaveOptions`.

### 4.5 Calculations (`calculation` entity)

Container entity `{id:"<storyEntityId>:calculation", type:"calculation", version:"1.6", entities:[…]}`
(the id uses the **story entity** id, not the resource id). Each calculation:
`id{id:<GUID>, type:"calculation"|"restrictedMeasure"|…, parentKey{type:"datasets", ids:[{id:<datasetId>, type:"dataset"}]}}`,
`name`, `format{options{min/maxFractionDigits}, scale{multiplier}, unit{symbol,suffix,toUse}, plusSign, minusSign}`,
`formula{text{display, symbolic, idMapping}, ast}`, `uqmVersion`. Notes:

- Three representations of one formula (`display` text, `symbolic`, `ast`); keep them consistent.
  `display` quotes the dataset alias and refers to other calculations as `[#Name]`:
  `["<alias>":MEASURE]*100`. AST nodes: `Function{Name:"*"|"-"|"+"|"/"|"IF"|">"|"<", Parameters}`,
  `Member{Name, id}`, constants as `Function{Name:"decfloat", Parameters:[Constant{Value, ValueType:"String"}]}`.
- A **restricted measure** adds `selections[]` and the equivalent `qmfSelections[]` (both).
- ⚠️ **Without `story.calculationsLoadOrder {calculationsLoadOrder:[<calcId>…], uqmVersion:"1.0"}` the
  calculations are not evaluated** (cells show `–`).
- Binding: the feed entry is `[{"calculationId":"<GUID>"}]` instead of `…measureId…`;
  `initialUQMExternalState.usedMeasures` and `story.data.measureSync[].id` use the same reference.
  The query model's `MembersRepo` gets `{CType:"Formula"|"MemberRestricted", KeyRef:{GroupName:"primaryStructure",
  ObjectName:<GUID>}}`; **the formula itself is not in the query model**, the client resolves it from the
  `calculation` entity. Dependencies need not be bound separately.
- ⚠️ A chart **without a row dimension** (a waterfall built from measures) still needs a `ffQuery` when it
  uses calculations; without it SAC never sends the formula — empty cells, no error. A bar chart with no
  row dimension and two measures stays empty; one dimension is mandatory.
- A calculation's own format (decimals, unit) is **not** applied in tables, only the table style.
- Percent: a calculation equal to the measure with `format.scale.multiplier:"1E2"` and
  `unit{symbol:"%",suffix:"%",toUse:"suffix"}` shows `0.3%` while the value stays a fraction (thresholds
  keep working on the fraction). `measure*100` with unit `%` does **not** show the unit. In tables use
  `measure*100` and put the unit in the column name. A value rounded to zero shows `+0,0`.

## 5. The cache layers — what SAC needs on load

Per query provider the story stores: (1) declarative **binding** (source of truth), (2) the serialized
Firefly **`ffQuery`** (`CType:"QueryModel"`, `DimensionsRepo`, `FilterRepo`, …), (3) a persisted InA
request in `story.data.persistedUqmQuery[]` (+`preExecuteUqmQueryIds`), (4) cached model metadata
`story.data.persistedUdm[]`, (5) a dataset snapshot `dataset.data.model`. Bisection against working
widgets **[observed]**:

| Block | Numeric point | Chart with dimension | Table |
|---|---|---|---|
| `persistedUqmQuery`, `preExecuteUqmQueryIds` | dispensable | dispensable | dispensable |
| `persistedUdm` | dispensable | dispensable (cold start tested) | dispensable — **for non-planning widgets only**; planning tables need it (§6) |
| `vizDefinition.ffQuery` / `dataRegion.ffQuery` | not needed (only as a script filter target) | **required**; minimum `{CType, DimensionsRepo, FilterRepo(measure selection)}` | **required** (+`relativeCoordinate`, `filterICElements` with filters) |
| `initialUQMExternalState` | **required** | **required** | not needed |

- So "the caches are derived" is true for (3)–(5), but **`ffQuery` is not a cache you can drop**.
- The server **rebuilds `persistedUqmQuery` on `updateContent`** (and on UI save) from what it sees;
  after a model change (e.g. a measure's aggregation) the table only picks it up once the story is
  written again. A thinner story after a write is normal: the pre-execute cache shrinks and is rebuilt
  on demand; pages render identically, only the first-start optimization is missing until the next UI save.
- A large share of the bytes of a typical story are caches/copies, and authored cell styling is
  concentrated in a few table-heavy stories; thumbnails and `contentBackup` are the safe-looking strip candidates
  **[hypothesis]**, not tested.
- Never invent hashes (`serviceValidationHashes`, `validationHash`, `styleLib` keys, `teamSignature`):
  copy them or clone a working example. Timestamps and counters: leave to the server.

## 6. Tables

- Planning-capable table: `dataRegion.planningAsExplicitStepEnabled: true` **and** a dataset `persistedUdm`
  entry with planning `dataModelInfo` (`leadingStructure`, planning data source, `modelId`,
  `validationHash:""`); remove `isNativeUQM`, set `disableEdit:false`, `version:"1.5"`. Both are required —
  without either the UI says "planning disabled for the selected table". Further flags (`openInInputMode`,
  `enableReadOnly`, `defaultDataEntryMode`, `fluidDataEntry`, `enforceDataLocks`, `showValidationWarnings`,
  `editableCellFillColor`, `storageFormat:"INA_REPO_DATA"`, `tableType:"CROSSTAB"`).
- Forecast layout: `tableType:"FORECAST"` + `dataRegion.forecastLayout{cutOverDateType, cutOverDate,
  lookBackOn, lookAheadOn, granularity, Range, sumFor, sumCalculationId, …}`, version × date × measure
  columns with `CustomSort` on versions, `hiddenTuples` to hide non-applicable quarters, a virtual "Sum" in
  `frontendCalculations`. A version attribute (cut-over) is not directly selectable as the switch date.
- Row height: `content.rowHeightSetting:3` + `rowHeightCustomPixels` (default ≈36 px). Scaling per measure
  `scale:"Unformatted"` cancels an inherited table scale (`null` *inherits*, cause of "+0,000").
  `dataRegion.showDetails:false` hides the filter/warning badge in the header.
  `readingLinesFrequency:0` does not remove zebra stripes under the table style. Column header = measure
  description / calculation name (rename via a factor-1 calculation). Column widths set in the JSON are
  not honoured (auto width).
- Exception aggregation `AVG` on a model measure breaks every InA query on the model
  (`../datasphere-sac-field-guide/SAC_KNOWLEDGE.md` §12) — don't use exception aggregation on measures that a story queries.
- Attribute sorting of a dimension: `SortType:"Field"` plus an extra dimension element `<Dim>.<ATTR>` on the
  "none" axis; zero-pad numeric sort attributes.

## 7. Scripts: the `@app` entity

All script state is in the `@app` entity; widget entities carry **only styling**.

| Key | Content |
|---|---|
| `app.names{<instanceId>:"Name"}` | readable names used in scripts — **mandatory** for any widget that has an event (without it the click does nothing, `../datasphere-sac-field-guide/SAC_SCRIPTING.md` §1) |
| `app.events{<instanceId>:{onClick\|onSelect\|onInitialization\|onActive\|onTimeout\|onResultChanged\|onIntent…:"<source>"}}` | one entry per widget containing **all** its events |
| `app.globalVars{<name>:{name,type,isArray,defaultValue}}` | typed (`integer` is fine) |
| `app.widgetAddOns{<instanceId>:{}}` | custom-widget instances |
| `appPages[]`, `scriptObjects[]`, `popups[]`, `timers[]`, `planningSequenceGadgets[]`, `multiActionGadgets[]`, `bookmarks[]` | technical objects |

Event keys (widgets, pages, timers) are given in `../datasphere-sac-field-guide/SAC_SCRIPTING.md` §1; script objects use
`[{"scriptObject":"<uuid>"}]` with `functionSignatures` ⇔ `functionImplementations` having identical
name sets.

- ⚠️ `usedApi` and `scriptObjects` are **not needed** for plain handlers; the server stores `@app`
  unchecked (wrong tokens, missing names and invalid code all save with `200`). Test every script
  change with real clicks in a visible window.
- Renaming a widget means changing `names`, the source text, the selector keys and the signatures
  consistently.
- Timers: `timers:[{instanceId:'[{"timer":"<uuid>"}]', payload:{runningState:"stop"}}]`, name in
  `names`, handler in `events[…].onTimeout`. Timer and page-lifecycle behaviour:
  `../datasphere-sac-field-guide/SAC_SCRIPTING.md` §2.1.
- **Initial visibility:** a section's `viewVisibility` must be `"auto"` or a **JSON-boolean string**
  (`"false"` hides in view mode); ⚠️ `"hidden"` breaks the page load (`../datasphere-sac-field-guide/SAC_SCRIPTING.md` §2.1).
- **Custom widget instance** (headless): page widget
  `class:"sap.fpa.ui.appBuilding.entity.sdk.SdkWidget"`, `definition:{entityId, autoJoinWidgetGroup:true, properties}`;
  entity `{type:"sdk_<widgetId>__<major>", vendorId:"SdkWidgetVendor", data:{properties, dataBindings:[…]}}`;
  `app.names`/`events` with that token, `app.widgetAddOns[<instance>] = {}`. Properties live in
  `entity.data.properties`; `definition.properties` stays empty. The widget host must be reachable
  unauthenticated; CSP behaviour: `../datasphere-sac-field-guide/SAC_SCRIPTING.md` §2.2.
- Navigation without script: a shape's `definition.link{type:"page", value:<pageId>}`; a text anchor
  `<a href="#page=<id>" class="sapLumiraStoryHyperlinkWidgetMixin" data-sap-link-type="page">`; a chart
  `vizDefinition.link`. 100+ such links were click-tested with real mouse events.
- Script names (widget `name`) must be unique story-wide ("duplicate script name").

## 8. Creating a story headless [observed]

```
contentlib createFolder {parentResId, name, description}
contentlib createTempContent {parentResId:"TEMP_<USER>", resourceType:"STORY", name, description,
    cdata:{title, isTemporary:true, content:{version:"4.24", entities:[story, @app]}},
    createOpt:{copiedSourceId:"", bCopyPrivateModels:true, enhancedProperties:{STORY_OPTIMIZED_INFO:"VIEW_EDIT_STORY2"}}}
contentlib updateContentAndMoveResource {resourceId, name, description, cdata, mobileSupport,
    updateOpt{enhancedProperties{…, CONTENT_SIZE}, ignoreVersion:false, localVer:1, …}, fetchOpt, auditLog,
    resourceIds:[id], targetParentResId:<folder>}      → story in the folder; the server converts `content` to `contentOptimized`
```
Templates for the three payloads come from one recorded "new story → save as" in the UI
(`SAC_BROWSER_AUTOMATION.md` §9). A *copy* has no headless verb we found (`copyResource` etc. answer
`ILLEGAL_OPERATION`); the UI "save as" works, or `createTempContent` + `updateContentAndMoveResource`
with the source's content. For editing an existing story you do not own the shape of, **append rather
than rebuild**: a generator that rebuilds the story discards foreign entities; an appender leaves all
existing entities/pages alone, adds pages, widget entities, dataset/alias, extends `appPages`/`names`/
`thresholds`, and removes only ids it created in earlier runs (kept in a side file). Existing pages
contain `null` widget holes — filter them when reading.

## 9. The server does not validate — failure catalogue

| Mistake | What you get |
|---|---|
| dangling `layoutId`, `null` holes, dataset without CUBE | `200` on save; error appears only in the client |
| script with wrong token / invalid code / missing `names` | `200`, handler never fires |
| `cdata` nested one level too deep | `500 DASHBOARD_CONTENT_INVALID` |
| chart without `ffQuery` / numeric point without `initialUQMExternalState` | blank widget |
| calculations without `calculationsLoadOrder` | cells `–` |
| page filter without its input-control widget | filter neither shown nor applied |
| `viewVisibility:"hidden"` | page fails to load |
| text-widget `backgroundColor` | **not rendered** in generated stories — use a pictogram shape with `fillColor` |
| writes from an open editor tab loaded **before** your API write | editor save overwrites your change; reload the tab, don't save |
| renaming a dataset/model id with a blind string replace | prefix trap: one id is a prefix of another and gets half-renamed; replace word-bounded, longest first, count occurrences before, expect zero old references after |

## 10. Rendering facts that decide layouts

- **Shell trap (grey shapes).** If the story renders in the app shell (header "Stories", opened from home
  or by changing the hash inside a loaded app) — and *always* when it contains a custom widget — SAC
  uses a different renderer. `PictogramShapeWidget`s without `themeOverrideSettings` ignore `fillColor`
  and paint a theme grey (≈ `#758CA4`, ~50 % opaque): tiles, headers and tabs turn slate and the text
  underneath seems missing. A fresh-tab direct URL looks fine. ⚠️ The same family: planning stories need
  `storyWideSettings['story.local.theme']`. **Fix:** on every shape set `fillColorSwatchId:""`,
  `strokeColorSwatchId:""` and `themeOverrideSettings{backgroundColor, border{format:"none"}, fillColor,
  strokeColor, strokeWidth, …SwatchId:""}`. **Test both entry paths.**
- Canvas 1920 px wide: page height 1032 (not 1080) avoids vertical and thereby horizontal scrollbars in
  a 1920×1080 viewer (toolbar ≈ 40 px). Shapes under ~12 px are not rendered exactly.
- Text widgets place the first line ~`9 + 0.4·fontSize` px below the widget top and clip at the bottom —
  position by the visible line top.
- **Numeric point:** boxes under ~56 px height format with a decimal *point* (`0.3%`), from 56 px with a
  comma — make all tiles 56 px high for consistent locale. Style: `userPreferences.title|subtitle =
  {visible:false}`, `properties.primaryDatapoint.categoryAxis.visible:false`,
  `…primaryDatapoint.valueAxis.style{fontSize,fontWeight,textAlign}`, `…scale.style`,
  `properties.general.useDynamicFontSize:false` (otherwise the font follows the box height).
- **Waterfall colours:** `vizDefinition.colorScheme.paletteDesc = {colors:[increase, decrease, total],
  type:"waterfall_standard", …}`. Variance colours in `themeOverrideSettings` and story-wide palettes
  do not act on the widget. The *first* element of a measure waterfall is always coloured as an
  increase; only the last is a total.
- **Measure colours** act only through `story.data.measureSync` (story-wide per measure).
  Sign colouring deterministic without thresholds: two calculations `IF(x>0,x,0)` and `IF(x<0,x,0)`
  stacked, colours per measure via `userPreferences.measure.colors` + `measureSync`.
- Number format: `userPreferences.general.label.userDefinedDecimalFormat.measureSelections[{id,decimalPlaces}]`;
  scale per axis `userDefinedNumberScales{valueAxis,valueAxis2}`; a secondary axis needs its own
  `scale2` (otherwise raw values like 40,000,000). `dataLabel.formatString` with an empty zero section does
  not hide zeros.
- Heatmap (`categoryAxis` = x, `categoryAxis2` = y, `color` = measure; stop 0 of the gradient = highest
  value), treemap, funnel, gauge and sankey render from generated JSON, but each needs its own required
  blocks (e.g. sankey result-set-manager repo and state).
- First open after a write is slower; a background tab throttles loading — bring the tab to front.
- Performance causes (script events, N re-queries on start): `../datasphere-sac-field-guide/SAC_SCRIPTING.md` §13.
