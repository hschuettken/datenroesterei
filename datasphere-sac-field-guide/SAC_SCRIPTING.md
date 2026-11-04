# SAC — Story & Application Scripting

> What the SAC scripting language can and cannot do, the API surface that matters, and the
> patterns and defects seen in productive stories and in SAP's own training material.
> Companion to `SAC_KNOWLEDGE.md` and `SAC_APIS.md`.
> Field notes from productive SAP Datasphere / SAP Analytics Cloud work.
> No customer-specific information.

SAC's scripting language looks like JavaScript and is a **typed subset** of it. Most of the
friction comes from three places: the missing language features, the type system, and member keys
arriving in hierarchy format.

## 1. The language is a subset

| Not available | Use instead |
|---|---|
| object literals / maps as data structures (`var m = {}; m[k] = …`) | primitives and typed arrays only — replace "collect per key" with several passes over the data |
| plain array literals (`var a = []`) | `ArrayUtils.create(Type.string)` |
| defining functions inside an event handler | **script objects** — and they are **per story**, so a helper written in one story does not exist in another |
| `undefined`/loose typing tricks | declare return types on script-object functions; a missing return type silently discards the value |
| the literal `null` | rejected outright ("You can't use "null" statement") — use an empty string, a sentinel number, or a length check |
| `ConvertUtils.integerToString` | does not exist; `ConvertUtils.numberToString` |
| reaching a widget on **another page** — also from a script object | forbidden (`Not able to access "Table_1" which is not in current page`); keep logic per page and pass state through global variables |

Two runtime facts that shape debugging: **validation errors surface as `console.error` in the
main frame** (readable over a browser automation channel), whereas a script's own
`console.log` may not — diagnose with `Application.showMessage` instead. And **events written into
the story JSON do fire — when the key has the right shape.** [observed] Widget events are keyed
`[{"story":"storyID"},{"<widgetToken>":"<widgetId>"}]`; **page** events are keyed
`[{"appPage":"<pageId>"}]` — *without* the `story` part; timers `[{"timer":"<uuid>"}]`. In
testing, navigation driven by generated **widget** `onClick` handlers worked with real clicks;
page `onActive` / `onInitialization` handlers with the `appPage` key fired in later navigation tests. An
earlier observation (one page's `onInitialization` ran, another page's `onActive` /
`onInitialization` did not) is **not resolved — verify on your release**: candidate causes are
the page-key shape and missing `appPages[]` metadata, which the editor derives on save. If a
generated page handler does not fire, open the page in the script editor once, save through the
UI, and diff what the editor added.

Mandatory for any widget with an event: an entry in `app.names` — without it the click does
nothing (variants tested without it failed). The server stores `@app` unchecked: wrong
tokens, missing names and invalid code all answer `200`. Test every script change with real
clicks and use `Application.showMessage` as the diagnostics channel. Storage details:
`../agent-operated-sap/SAC_STORY_FORMAT.md` §7.

More limits seen in generated and inherited scripts [observed unless noted]:

| Behaviour | Consequence |
|---|---|
| local declarations are **event-wide**: the same `var` name in two separate branches of one handler is rejected | give every generated block its own variable prefix; lint for duplicate declarations before building |
| `ConvertUtils.numberToString` accepts **one** argument (in the tested tenant) | round before the call |
| an accumulator initialised as `0` is typed integer | initialise with `0.0` for decimals |
| `getWidgets()` needs a parameter (`getWidgets({type: WidgetType.Table})`); `cast(Type.Table)` is red in the editor | compare with `!== undefined` |
| `Widget` has no `getDataSource()`; on a table it does, and `DataSource.getInfo()` returns `modelId`/`modelName` | go through the concrete widget |
| `getDimensions()` takes no parameters (`getDimensions(Axis.Rows)` broke `onInitialization`) | `Table.getDimensionsOnRows()` / `…OnColumns()` |
| no `for-in`, no `JSON`, no `parseInt` (`ConvertUtils.stringToInteger` / `stringToNumber`), no ternary, no empty array literal | `if/else`, pipe-separated strings with `split("|")`, `ArrayUtils.create(Type)` |
| structured data between widget and script travels as a pipe string; widget events carry no parameters | signal-then-fetch: the widget raises a bare event, the script calls a getter on the widget |
| `rankBy` on account structures fails | compute top-N in the widget, `sortByValue` in the script |
| only one export call per event (PDF *and* PPT in one event is not possible) [documented] | separate events |
| `Application.refreshData()` does not wait for the widgets to finish rendering [documented] | continue in `onResultChanged` |
| `onResize` fires every 500 ms while the window size changes [documented] | no heavy work there |

The one structured type you do use as a literal is the **member payload** for master-data writes
(`{id, description, properties:{…}}`), which is accepted because it is a typed API argument.

**The most common self-inflicted bug in script objects:** a function whose body computes the right
value but has **no `return`, and no declared return type**. It validates, it runs, it returns
nothing. Check both when reviewing.

## 2. The API surface

The authoritative catalogue is SAP's **Optimized Story Experience API Reference Guide** (see §14),
which is organised alphabetically by class. What follows is a map of it — what exists, grouped by
what you would go looking for.

| Category | Classes |
|---|---|
| **Application** | `Application`, `ApplicationPage`, `BookmarkSet`, `DataChangeInsights`, `Scheduling`, `SearchToInsight` |
| **Data sources** | `DataSource`, `FileDataSource`, `InputControlDataSource`, `CommentingDataSource`, `BpcPlanningSequenceDataSource` |
| **Planning** | `Planning`, `PlanningModel`, `PlanningVersion`, `DataLocking`, `DataAction`, `MultiAction`, `BpcPlanningSequence` |
| **Visualisation widgets** | `Chart`, `Table`, `GeoMap`, `RVisualization`, `ValueDriverTree` |
| **Input controls** | `InputControl`, `Dropdown`, `ListBox`, `CheckboxGroup`, `RadioButtonGroup`, `Slider`, `RangeSlider`, `InputField`, `TextArea` |
| **Layout & navigation** | `Panel`, `FlowPanel`, `PageBook`, `TabStrip`, `Popup`, `StoryPopup`, `FilterPanel` |
| **Display** | `Image`, `Shape`, `Text`, `Button`, `Timer` |
| **Utilities** | `ArrayUtils`, `ConvertUtils`, `StringUtils`, `NavigationUtils`, `DateFormat`, `NumberFormat`, `CurrentDateTime`, `Range`, `TimeRange`, `UrlParameter`, `LayoutValue` |
| **Export** | PDF, Excel, CSV and PowerPoint export APIs |

The subset that carries most day-to-day work:

| Object | Methods worth knowing |
|---|---|
| `Application` | `showMessage(ApplicationMessageType.…)`, `showBusyIndicator` / `hideBusyIndicator`, `refreshData`, `getFileDataSource(<modelId>)` |
| `PlanningModel` | `getMembers(<dim>[, {limit: n}])`, `getMember(<dim>, <key>)`, `createMembers`, `updateMembers`, `deleteMembers`, `getPlanning()`, plus the private-version family (§8) |
| `Planning` | `getPublicVersion(s)`, `getPrivateVersion(s)`, `getDataLocking()`, `getPlanningAreaInfo()`, `submitData()`, `setUserInput()`, `isEnabled()` / `setEnabled()` |
| `Table` | `getSelections()`, `getDataSource().getResultSet([selection])` |
| `DataAction` / `MultiAction` | `setParameterValue`, `getParameterValue`, `setAllMembersSelected`, `isAllMembersSelected`, `execute()`, `executeInBackground()`, `onExecutionStatusUpdate`, `bindInputControl` |
| `Dropdown` / `ListBox` | `removeAllItems`, `addItem(key[, text])`, `setSelectedKey`, `getSelectedKey` |
| `InputField` | `getValue`, `setValue` |
| `StoryPopup` | `open`, `close`, and `onButtonClick(buttonId)` — `button1` = OK, `button2` = Cancel |

A story's own `usedApi` inventory (readable through the story definition, `SAC_APIS.md` §6) is the
fastest way to see which of these an existing story actually touches before you change it.

> **Version the reference against your tenant.** The guide is published per release; methods do get
> added. If a call the documentation shows does not resolve in the editor, check the guide's
> version against your tenant's release before assuming you have the syntax wrong.

### 2.1 Technical objects and page lifecycle [observed]

- **Timer** (technical object): `Timer.start(seconds)`, `Timer.stop()`. The `onTimeout` handler
  can call `Application.setActivePage(...)` and set global variables, but **cannot reach any
  widget** (app level). Two timers in parallel are fine; a timer-driven guided tour is a
  straightforward use.
- **Page events:** `onActive` fires on every page switch including a return; `onInitialization`
  once per page, also when the page is the start of a deep link. `Widget.setVisible`,
  `Button.setText`, `Application.setActivePage` and `refreshData` work from page scripts.
  Cross-page access to a widget stays forbidden (§1): pass state through global variables and
  consume it in the target page's `onActive`.
- **Initial visibility:** a section's `viewVisibility` accepts `"auto"` or a JSON-boolean string;
  `"false"` hides at load (a script can show it), but ⚠️ `"hidden"` makes the **page fail to
  load** ("is not valid JSON").
- Script variables may be typed `integer`.
- **Chart dynamics are data binding, not type switching:** there is no `setChartType`; a
  chart-type switcher is parallel widgets plus `setVisible` (SAP's own pattern); dimensions and
  members change with `addDimension` / `addMember` / `removeMember`. [documented]
- **Table formatting from script:** there is no conditional-formatting / threshold API for
  tables, and a script in the story also changes how the *first* data request treats stored
  thresholds. The commonly repeated "scripts switch thresholds off" is not what was observed; the
  mechanism and the fix are in `../agent-operated-sap/SAC_THRESHOLDS_TRAFFIC_LIGHTS.md` §3 and §6.

### 2.2 Reaching outside SAC from a story [documented unless noted]

The script API has **no HTTP client** (`fetch`, `XMLHttpRequest`, `NetworkAccess` appear nowhere
in the 2026.15 reference). The sanctioned side doors:

| # | Channel | Direction | Notes |
|---|---|---|---|
| A | **Custom widget** (web component) with `fetch` | browser → any HTTPS service | CORS at the target; tenant CSP allow-list if CSP is on; widget upload is an admin task; browsers ≥ Chrome/Edge 79 |
| B | **Web-page widget + `postMessage`** | iframe ↔ story script | the target page must allow framing (`frame-ancestors <SAC URL>` / `X-Frame-Options`), blank otherwise; shows as a placeholder in PDF export |
| C | **OData-service technical object** | script → backend OData V4 | only over an existing live connection with CORS (S/4, BW, HANA, BPC); simple parameter types; max 1,000 entities without query options; **not** for charts/tables; availability in the optimized story experience to be checked |
| D | **Multi-action REST** | external → SAC | `SAC_KNOWLEDGE.md` §7.5 |
| E | `Image.setImage(url)` | script → browser GET | rendering by your own service (badge, sparkline); no return channel |
| F | `NavigationUtils.openUrl(url, newTab)` | script → new tab | ignored during scheduled runs; pop-up blockers |
| G | `Application.postMessage` / `onPostMessageReceived` | story embedded in a host iframe ↔ host | host origin must be in *Trusted Origins* |
| H | indirect: multi action → export → external engine → import | SAC ↔ outside | for logic advanced formulas cannot do (e.g. SQL/Python) |

Nothing in the script API calls Datasphere; Datasphere is consumed only as a live data source.
**The three allow-lists are not the same thing:**

| List | Where | Governs |
|---|---|---|
| **CSP trusted domains** | System administration → Security → Content Security Policy (directives per domain: `script-src`, `connect-src`, `img-src`, `style-src`, `font-src` — **`frame-src` is not selectable**) | what the *story page* may load/call; relevant only if CSP is switched on; violation = blank widget + console "CSP error … blocked URI" |
| **Trusted Origins** | System administration → App integration | who may embed *SAC in an iframe* |
| **CORS at your server** | your backend | whether the browser hands the response to the SAC origin (needed only for the fetch/XHR channel; an iframe navigation or `postMessage` needs no CORS, but the host must permit framing — `frame-ancestors` / `X-Frame-Options` — and both sides must validate origins: a specific `targetOrigin` when sending, an `event.origin` check when receiving) |

Whether a CSP is active on a tenant is not visible from the story; a widget host that worked on
one tenant says nothing about another — plan an admin approval for productive tenants.
*Field observation, re-test on your tenant:* in one test the app page sent only
`frame-ancestors`, and external scripts and `fetch` from a custom widget worked **with no
allow-list entry** on that tenant.

## 3. Reading filters — story filter vs widget filter

The story-level filter is read through the **file data source**, not through a widget:

```js
var filter = ArrayUtils.create(Type.string);
var f = Application.getFileDataSource("<modelId>").getDimensionFilters("<Dimension>")[0];

if (f === undefined) { return filter; }                       // "All" → empty array, do not restrict
if (f.type === FilterValueType.Single) {
    filter[0] = cast(Type.SingleFilterValue, f).value;
} else if (f.type === FilterValueType.Multiple) {
    filter = cast(Type.MultipleFilterValue, f).values;
}
return FormattingFunctions.separateFromHierarchyFormat(filter);
```

Three things go wrong here in practice:

1. **`getDimensionFilters` returns an empty array when the filter is on "All"** — `[0]` on an empty
   array kills the script. Guard for `undefined`.
2. **The model id is usually hardcoded** as a string literal. After a model migration this silently
   reads the *old* model's filters. Make it an argument, and when you migrate a story remember that
   model id, dimension names **and** hierarchy names all change together — an id swap alone is not
   enough.
3. ⚠️ **Dimension names are often prefixes of one another** (`X_Customer` vs `X_Customer_SAC`). A
   naive search-and-replace across a story definition destroys the already-migrated references.
   Count first, replace by descending length or with word boundaries, and verify the residual count
   before saving.

### The filter contract for scripts that evaluate data

**`getDimensionFilters()` is not an inventory of the effective filters** (this generalises
item 1 above). Against a live Datasphere model, a *native story filter* reduced
`getResultSet()` to the chosen segment while `getDimensionFilters("<Dimension>")` stayed empty; a
native *widget* filter was readable; time filters are not returned at all [documented]. An empty
array must never be labelled "unfiltered". [observed] A runtime application therefore has to:

1. fix its **leading data source** and the filter dimensions it supports;
2. derive the effective candidate space from the **result set**, not from the filter list (the
   visible period can be read from `getDataSelections({})` over *all* cells, numeric members
   only — the first 500 cells may be an "all years" row);
3. treat an independent widget filter as *not* a global context;
4. not assume cross-model mappings — derive them through booked keys and apply them on the
   target page.

**Timing:** after setting a filter, wait for `onResultChanged`; do not report the old result set
as the new finding in the same event. Initial table results can exist *before* the event is
registered — also check data readiness in the local `onInitialization` / `onActive`. **Several
filter setters in one event can silently overwrite each other** — one changed dimension per
result tick (the same discipline as the next subsection). One `@app.events` entry per widget
holds all its events. Money amounts carry the currency read from the result set, not a
hard-coded one.

### Dimension instances are per model dataset, not per widget

`Category`, `Category.Group`, `Category.SubGroup` — and `Date.YEAR` / `Date.CALMONTH` — are
**one instance** per model dataset in an optimized story. Four variants all fail with
`Store.CanNotRecreateInstance` or "instance already exists":

- removing one level and adding another level of the same base in the same script run;
- adding a level while the base (or another level) sits on a widget of the same model;
- a Linked-Analysis filter (widget) and `setDimensionFilter` (script) on the same dimension in
  the same tick;
- a custom widget's own data-source filter and a script filter in the same tick.

The error arrives as "script execution failed" with no cause; only the `dimensionId` in the
developer message names the base. **Separate everything that touches the same base into
different events or ticks** (a few hundred milliseconds apart is enough), remember bases removed
in a run and do not re-add them in the same run, and skip filters the widget already applied
through Linked Analysis.

## 4. Hierarchy format — the conversion everyone needs

Anything coming out of a **filter** or a **table selection** on a hierarchical dimension is
bracketed (`[All].[2026].[202603]`, `[Product].[ProductHierarchy].&[P_ALL]`), while
`setParameterValue` and the member APIs want the **bare key**. Values from a dropdown you filled
yourself are already bare.

```js
// separateFromHierarchyFormat(values: [string]) : [string]
var result = ArrayUtils.create(Type.string);
for (var i = 0; i < values.length; i++) {
    var s = values[i];
    var open = s.lastIndexOf("["), close = s.lastIndexOf("]");
    result[i] = (open >= 0 && close > open) ? s.substring(open + 1, close) : s;
}
return result;
```

On a flat dimension the cut is a no-op, so it is safe to apply unconditionally — which is exactly
what makes it a good shared helper. The same cut is needed on `onAfterDataEntryProcess` contexts
(`SAC_KNOWLEDGE.md` §12).

## 5. Reading master data and result sets

```js
// members + attributes
var members = PlanningModel_1.getMembers("<Dimension>", {limit: 20000});
members[i].id; members[i].description; members[i].properties["<Attribute>"];

// one member
var m = PlanningModel_1.getMember("<Dimension>", <key>);

// result set of a table, optionally narrowed to the selection
var rs = tbl.getDataSource().getResultSet(tbl.getSelections()[0]);
rs["<Dimension>"].properties["<Dimension>.<Attribute>"];   // attribute of a dimension member
rs["<Account>"].formattedValue;                             // the displayed cell value
```

- **`getMembers` has a default result limit** — pass `{limit: n}` explicitly when the dimension is
  large, and sanity-check the returned count. A silently truncated member list produces a dropdown
  that looks fine and is missing entries.
- **Version properties are read this way too**, which is the supported alternative to hardcoding
  calendar logic: `rs["Version"].properties["Version.lastActualMonth"]`.
- **Deduplicating by comparing with the previous element only works if the source is sorted.** The
  common "distinct attribute values" loop in sample code relies on `getMembers` ordering; if you
  need distinctness, do not assume it.

## 6. Master-data CRUD from a story

```js
var member = { id: productId, description: description,
               properties: { Weight: weight, ManuallyCreated: manuallyCreated },
               // parent-child hierarchy assignment is part of the member payload:
               hierarchies: { "<HierarchyId>": { parentId: "<parentKey>",
                                                 previousSiblingId: "<siblingKey>" } } };

var ok = PlanningModel_1.createMembers("<Dimension>", member);   // updateMembers / deleteMembers
if (ok === true) {
    Application.showMessage(ApplicationMessageType.Success, "Created.");
    Application.refreshData();
} else {
    Application.showMessage(ApplicationMessageType.Error, "Failed.");
}
```

`deleteMembers` takes an array of **bare keys** — selections must go through the hierarchy strip
(§4) first. Numeric-looking attributes are frequently `NVARCHAR`, so validate with
`ConvertUtils.stringToNumber(x).toString() === "NaN"` before writing.

**The `hierarchies` field closes the Data Import Service gap.** The DIS cannot import
hierarchy content (see `SAC_APIS.md` §2) — but it *can* load a parent key into an ordinary
temp attribute. A script can then finish the job: `getMembers` (mind the limit), read
`properties["<TempParentAttr>"]`, and `updateMembers` with
`hierarchies: {"<HierarchyId>": {parentId: …}}`. Requirements: the hierarchy definition must
already exist on the dimension (neither DIS nor this API creates one), the model must be a
planning model, the user needs member-maintenance rights, and scripts only run on user
interaction — so the copy step is a button/`onInitialization` in an admin story, not a
scheduler. Chunk large dimensions; a scripted loop is far slower than a native import.

⚠️ **Popup buffers must be reset by the caller.** The standard create/update popup pattern keeps
the field values in global variables and fills the inputs in `onOpen`. If the "create" entry point
does not clear them, Create opens pre-filled with the previously edited record — a data-quality
bug that looks like a UI glitch.

## 7. Parametrising and running data and multi actions

```js
DA.setParameterValue("targetVersion",   "public.Forecast1");   // SINGLE → string
DA.setParameterValue("Product",         products);             // MULTI  → [string]
DA.setAllMembersSelected("<Dimension>", "<Hierarchy>");        // "everything" without listing it
```

- **Cardinality is type-checked**: a `SINGLE` parameter takes a string, a `MULTI` one takes a typed
  array. Wrap single values with `ArrayUtils.create` where needed.
- `getParameterValue` and `isAllMembersSelected` read the current state back — useful for a
  "what will this run do?" confirmation before firing.
- `bindInputControl()` ties a parameter to an input control so the planner's selection flows in
  without any script at all. Prefer it over reading the widget yourself where the mapping is 1:1.

### Synchronous vs background execution

There are two execution methods, and the choice matters as soon as an action runs longer than a
few seconds:

| | `execute()` | `executeInBackground()` |
|---|---|---|
| Behaviour | runs synchronously, the story waits | queues the run and returns immediately |
| Returns | `DataActionExecutionResponse` | `DataActionBackgroundExecutionResponse` |
| Status values | `Accepted`, `Queued`, `Running`, `Success`, `Canceled`, `Error` | `Accepted`, `Error` |

**The six statuses are the reason not to write `if Success … else if Error …`.** A run that comes
back `Queued` or `Running` is neither, and a story that only handles two of them shows the user
nothing at all — the single most common defect in inherited planning stories.

```js
DA.onExecutionStatusUpdate = function(response) {
    if (response.status === DataActionExecutionResponseStatus.Success) {
        Application.showMessage(ApplicationMessageType.Success, "Done.");
        Application.refreshData();
    } else if (response.status === DataActionExecutionResponseStatus.Error) {
        Application.showMessage(ApplicationMessageType.Error, "Failed.");
    } else if (response.status === DataActionExecutionResponseStatus.Canceled) {
        Application.showMessage(ApplicationMessageType.Warning, "Cancelled.");
    } else {
        // Accepted / Queued / Running — keep the busy indicator up, say something
    }
};
```

`onExecutionStatusUpdate` is the event that makes `executeInBackground()` usable: it fires on
status changes, so the story can leave the user free while a long prefill runs and report when it
finishes. For anything a planner triggers on a large model, background execution plus this handler
is the better pattern — a synchronous `execute()` on a big scope leaves the story frozen with no
way to tell whether it is working or hung.

- **Pair `showBusyIndicator()` with `hideBusyIndicator()`.** Calling only the hide half — very
  common in inherited stories — means long-running actions give no feedback at all.
- **Verify which model the action gadget is bound to.** A story whose tables bind to one model and
  whose scripted action gadget still points at another runs happily and writes into the wrong
  model. After any model migration this is the first thing to check, and it is invisible on the
  canvas.

---

## 8. The planning API — versions, private versions and data locking

This is the part of the surface most stories never touch, and it is where the operational
capabilities sit.

### Versions

```js
var planning = tbl.getPlanning();
planning.getPublicVersion("<name>").publish();      // works for any version — derive the name,
                                                     // never hardcode it in a save button
var v = planning.getPrivateVersion("<name>");
v.copy(); v.deleteVersion(); v.undo(); v.redo(); v.getId(); v.getDisplayId();
```

`undo()` / `redo()` on a version are worth knowing: they give a planning story a real undo for
data entry, which users ask for constantly and which most implementations answer with "restore
from a backup version".

### Private-version housekeeping — the counterpart to the row limit

```js
PlanningModel_1.getModelPrivateVersions();          // all private versions of the model
PlanningModel_1.deleteModelPrivateVersions([...]);  // specific ones, by id
PlanningModel_1.deleteAllModelPrivateVersions();    // everything
```

Every private and public-edit version carries its own data snapshot, and they accumulate
unnoticed — abandoned edit sessions, users who never published, versions left behind by failed
runs. That is the same mechanism behind the private-version row limit described in
`SAC_KNOWLEDGE.md` §12: the limit is about **materialisation**, and stale private versions are
materialised data nobody is using.

⚠️ `deleteAllModelPrivateVersions()` destroys other people's unpublished work. It belongs behind
an admin-only screen with a confirmation, never on a general planning page — and the polite
version of this feature lists them first (`getModelPrivateVersions()` returns owner, category and
creation time) so an administrator can see whose work they are about to discard.

### Data locking from a script

```js
var locking = tbl.getPlanning().getDataLocking();
locking.getState(...); locking.setState(...);       // single slice
locking.getStates(...); locking.setStates(...);     // batch
```

States: **`Open`**, **`Locked`**, **`Restricted`** (lock owners only), and **`Mixed`** — which is
a *read* result, not something you set: it means the queried region contains more than one state.
Code that compares against `Open` and treats everything else as locked will misreport a mixed
region; handle it explicitly.

Scripted locking is what lets a release workflow live in the story rather than in a multi action —
useful when the lock scope depends on what the user just selected. The multi-action data-locking
step (`SAC_KNOWLEDGE.md` §7.2) remains the right tool when the scope is fixed and the locking is
part of a scheduled sequence.

### Planning area and submission

`getPlanningAreaInfo()` reports the model's planning area — the setting that bounds how much data
a private version materialises. A story that runs heavy data actions can read it to fail fast with
a meaningful message instead of letting the run hit the row limit. `submitData()` and
`setUserInput()` cover programmatic data entry where a table's own entry grid is not the right UI.

---

## 9. Utility classes

Small, and repeatedly re-implemented by hand in stories that did not know they existed:

| Class | What it saves you |
|---|---|
| `NavigationUtils` | `createStoryUrl` / `openStory`, `createApplicationUrl` / `openApplication`, `openDataAnalyzer`, `openInsight`, `openUrl` — **the supported way to navigate between stories with parameters.** Hand-rolled "URL composer" script objects that build story links by string concatenation are a common and avoidable maintenance burden |
| `UrlParameter` | `create()` — build the parameters those navigation calls take, instead of concatenating query strings |
| `StringUtils` | `replaceAll()` — the missing string method that scripts most often reach for |
| `ConvertUtils` | `stringToNumber`, `stringToInteger`, `numberToString` — mandatory, because numeric-looking attributes are usually strings |
| `NumberFormat` | `create` / `format`, decimal and grouping separators, maximum decimal places, scaling factor — formatting a figure into a text widget without inventing rounding |
| `DateFormat` | `format()` for temporal values |
| `CurrentDateTime` | `createCalendarDateTime()` / `createFiscalDateTime()` — **fiscal-aware "today"**, which is what planning stories actually need and hand-written date maths gets wrong |
| `Range` / `TimeRange` | `create`, plus `createMonthRange` / `createWeekRange` / `createYearRange` — typed ranges for filters and parameters rather than assembled member lists |
| `ArrayUtils` | `create()` — the only way to make a typed array (§1) |
| `LayoutValue` | `create()` — programmatic layout, for dynamic panels |

Two of these deserve to be house rules: **use `NavigationUtils` for every story-to-story jump**,
and **use `CurrentDateTime.createFiscalDateTime()` instead of deriving the fiscal period from the
calendar date in script**.

## 10. A layering that stays maintainable

The structure worth adopting — and the one SAP's own training material implies with its stubs:

- **Generic helpers in one script object**: read a dropdown key, read a filter value, set one
  parameter, execute-and-report. No story-specific knowledge.
- **A story-specific wrapper in a second script object**: "fill this multi action completely",
  which knows the parameter names and where each value comes from.
- **Event handlers stay thin** — read one widget, call the wrapper, refresh. If a handler is longer
  than about ten lines, the logic belongs in a script object.

Two habits that pay off immediately: keep **filter values in global variables** written by the
handler that owns the widget (rather than re-reading widgets from everywhere), and capture the
**initial state of input controls in `onInitialization`** so a "reset filters" button is three
lines rather than a rebuild.

## 11. Review checklist for inherited story scripts

Every item below was found in production or in official training material:

- [ ] script-object functions with a computed value but **no `return` / no return type**
- [ ] hardcoded **model IDs**, dimension names and hierarchy names (breaks on migration)
- [ ] hardcoded **calendar logic** per version instead of reading version properties
- [ ] loops iterating over the **wrong `.length`** (a string's length instead of the array's)
- [ ] `debugger;` statements left in
- [ ] `hideBusyIndicator()` without a matching `showBusyIndicator()`
- [ ] `onActive` / `onInitialization` debug leftovers that clobber globals **on every page
      activation**, including on return from a popup
- [ ] a Cancel branch trapped inside the `else` of a validation check — Cancel stops working
      exactly when the input is invalid
- [ ] popup buffers never reset between create and update
- [ ] `execute()` status handling that covers only Success and Error — there are six (§7)
- [ ] a long-running action run with `execute()` instead of `executeInBackground()` + `onExecutionStatusUpdate`, freezing the story
- [ ] hand-rolled URL composition for story navigation instead of `NavigationUtils` (§9)
- [ ] fiscal periods derived from calendar dates in script instead of `CurrentDateTime.createFiscalDateTime()`
- [ ] widgets bound to a different model than the scripted action gadget
- [ ] declared-but-unused global variables (harmless, but a reliable sign of unfinished work)
- [ ] a script object that reaches into widgets of another page (fails at validation, §1)
- [ ] two operations on the same dimension base in one event (`CanNotRecreateInstance`, §3)

---

## 12. Custom widgets — the delivery traps

Custom widgets (Analytic Applications → Custom Widgets, a JSON manifest plus hosted
JavaScript) are straightforward to write and surprisingly hard to *ship*. Every item below was
measured in a tenant; none is visible from the code.

1. **The manifest `version` is strict `x.y.z`.** A pre-release suffix (`3.4.0-beta.11`) is
   rejected at upload. Keep build identifiers in the version control log, never in the tenant
   JSON.
2. **SAC caches widget files per URL, not per manifest version.** With an unchanged URL the
   tenant keeps running the old file indefinitely — after re-uploading the manifest *and* after
   removing and re-inserting the widget. The failure disguises itself as a code bug. Stamp a
   version into every web-component URL (`…/widget.js?v=<version>`) at delivery time; let the
   main script read its own version off its own address and pass it to everything it lazy-loads.
3. **`[hidden]` loses against any author rule that sets `display`.** An overlay with
   `.x{display:flex}` and the `hidden` attribute is never hidden, because `[hidden]{display:none}`
   comes from the browser's user-agent stylesheet. Symptom: the tile draws its frame, the
   content stays white, and the DOM looks healthy (`element.hidden === true`). Always ship
   `.x[hidden]{display:none}` alongside.
4. **The host must be reachable from the user's browser, unauthenticated.** SAC loads widget
   resources at runtime, cross-origin, from the *viewer's* browser. Any authentication layer in
   front (SSO, access proxy, basic auth) breaks the load, and an internal server does not reach
   a customer laptop. Consequence: no customer data, names or tenant URLs in the JavaScript.
   Set `Access-Control-Allow-Origin` in exactly **one** rule (concatenated headers become
   `*, *`, which is invalid), and disable CDN caching for the widget host or changes stay
   invisible for hours.
5. When the widget is embedded in an iframe of its own, check the `targetOrigin` of every
   `postMessage` — the SAC frame is not the origin you tested against locally.
6. **A widget should not join data.** The browser is the wrong place for it — the tempting
   pattern (fetch two result sets, join on the drill-down key in the widget) is slow, breaks on
   pagination and duplicates model logic. Send the question plus context (filters, selection) to
   a backend that owns the data; bring back a result, or a list of proposals the story script
   writes into a private version.
7. **One widget that is not Lite-Viewer-capable (`supportsLWV:false`) pulls the whole story out
   of the Lite Viewer.** Check the flag.
8. **A story that contains a custom widget opens in the app shell with a different renderer**:
   shapes without explicit theme override settings turn theme-grey
   (`../agent-operated-sap/SAC_STORY_FORMAT.md` §10).
9. **A widget instance can be written into a story headless** — entity shape and the
   `entity.data.properties` rule in `../agent-operated-sap/SAC_STORY_FORMAT.md` §7. The widget host
   must be reachable unauthenticated (item 4).
10. **Never put a credential in script-object source, a click handler, a global-variable default
    or a widget property.** Story JSON is readable by everyone who can export or dump stories;
    credentials can end up in all four places. Route calls through a
    token-exchanging proxy; direct browser → data-platform calls fail on CORS and
    third-party-cookie rules inside the SAC iframe.

---

## 13. Performance budget for scripted stories [documented unless noted; weight budget: field observation, unverified on the current release]

- Weight budget **5 units per page**: popup 0.2; button / dropdown / switch / panel / input 0.1;
  filter line 0.1; chart 0.3; table 0.6; geo map 1.0; expanded filter 0.4. (4.8 is already the
  border.)
- Charts ≤ ~500 data points; collapse dimensions with ≥ 100 members; top-N manual rather than
  automatic; background images ≤ 1 MB (prefer SVG); fewer pages.
- Loading: *viewport loading* (default, view mode only), *background loading*, *none* (edit menu
  → data refresh loading optimisation). Set **"always initialize on startup"** for every widget
  touched in `onInitialization` (inside a container it works only if the container is visible or
  also set); pure "data pool" widgets go directly on the page.
- `ds.setRefreshPaused(true)` until filters are set; `PauseMode.Auto` pauses invisible widgets;
  "refresh active widgets only".
- Fewer round trips: pass `MemberInfo` to `setDimensionFilter`; `loadDescriptions:false` for BW
  `setVariableValue`.
- Several `setDimensionFilter` calls on N widgets in `onInitialization` cost N+1 queries — use a
  static widget filter for the start state. [observed] Removing all script events from a
  generated story halved the data requests per page. [observed]
- Measuring load time and persisting a slow federated view: `../agent-operated-sap/VERIFICATION_LOOPS.md`.

---

## 14. Sources

- **Optimized Story Experience API Reference Guide** (published per release; the class catalogue,
  method signatures, enums and event handlers) —
  `help.sap.com/doc/1639cb9ccaa54b2592224df577abe822`
- SAP Analytics Cloud Help: analytic applications / optimized story experience scripting
- Productive planning implementations and SAP training material (the defect checklist in §11 is
  drawn from both).
