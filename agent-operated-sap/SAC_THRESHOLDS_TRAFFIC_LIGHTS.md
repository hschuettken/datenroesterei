# SAC — Thresholds (Traffic Lights) in Generated and Scripted Stories

> Thresholds were the single feature that produced the most wrong conclusions when building stories with an agent —
> "scripts disable thresholds", "the client discards filtered thresholds", "SAC can't scope a threshold
> to a column" were each stated, tested, and later corrected. This file records the mechanism as it is
> currently understood, the order in which the explanations were falsified, and what stays fragile.
> Field notes from live Datasphere-backed stories, SAC 2026.15–2026.21. No customer-specific information.
> Tags: **[observed]**, **[documented]**, **[hypothesis]**. Companion: `SAC_STORY_FORMAT.md`.

## 1. What a threshold is, in the file

A story threshold lives in `story.data.thresholds.story[<datasetId>][<accountId>][<thresholdId>]`
**[observed]**:

```jsonc
{ "accountId": "<measure id or calculation GUID>",
  "accountEntityId": { "id": "<same>", "type": "member|calculation", "parentKey": { … dataset … } },
  "dimension": "CustomDimension1",                 // the measure structure
  "compareType": "Number Range",
  "intervals": [ { "low":0, "high":null, "lowInclusive":true, "highInclusive":false,
                   "color":"#256f3a", "colorSwatchId":"", "icon":…, "semanticType":… , "label":"…" }, … ],
  "filters": [ { "id": { "id":"<dimension>", "type":"dimension", "parentKey":{ "id":"<datasetId>", "type":"dataset" } },
                 "membersExcluded": false, "filter": ["<member key>"], "filterDisplayNames": ["<caption>"],
                 "isAllMemberNode": false, "hierarchyName": "flat", "showType": "1",
                 "filterIdPaths": [], "filterDescriptionPaths": [] } ] }
```
- A threshold = **measure + ranges + filter**. In the UI (right-click a value cell → *Add threshold →
  New threshold*) the filter block is **pre-filled with the coordinates of the clicked cell**
  (`COL = …`, `ROW = …`). ⚠️ Leaving it colours exactly one cell; deleting it entirely colours
  everything. Each filter row can be turned into a multi-member selection. The sub-menu also offers
  *model-defined / story-defined / none* as the threshold source.
- `intervals[].colorSwatchId:""` plus `color:"#hex"` overrides the theme. `semanticType:"critical"`
  forces the theme's red, so omit it when you want your own colour.
- Where the threshold is *effective* is decided by the widget (§2), not by the story-level set.

## 2. Three things must agree, or nothing is coloured

1. **The story-level threshold** (§1).
2. **The widget binding**
   `vizDefinition.userPreferences.threshold` / `tableDefinition.userPreferences.threshold`:
   ```jsonc
   { "[{\"datasetId\":DS}]": { "[{\"datasetId\":DS},{\"dimensionId\":\"CustomDimension1\"},{\"measureId\":M}]":
       { "selectedDimensions": [ "[{\"datasetId\":DS},{\"dimensionId\":\"<filter dim>\"}]" ],
         "thresholdSource": "story", "isCrossCalcThreshold": false } } }
   ```
   For a calculation, `M` is `calculationId` form.
3. **The saved query model of the widget** (`vizDefinition.ffQuery`; for tables the `dataRegion.ffQuery`
   JSON string) must carry the active references:
   ```jsonc
   "FormulaExceptionManager": { "CType":"FormulaExceptions", "ActiveStatusModelExceptions":[],
     "FormulaExceptions":[ { "CType":"FormulaException",
                             "KeyRef":{ "GroupName":"formulaException", "ObjectName":"<thresholdId>" } } ],
     "FormulaResultVisible": true }   // true in generated charts; existing tables carried false and coloured too
   ```
   The `FormulaExceptions` list is what matters. Thresholds then go to Datasphere as InA `Exceptions[…Threshold…]` in the data request (with
   `EvaluateOn` = the filter dimension for scoped ones).

### `selectedDimensions` decides *which* story thresholds a widget applies **[observed]**

The client keeps only thresholds whose **set of filter dimensions equals `selectedDimensions`** (sorted
list comparison; the SAC bundle function is `_isThresholdSelected`). Consequences:

- `selectedDimensions: []` → only **filter-less** thresholds are applied; a threshold *with* a column
  filter is silently ignored.
- A filter-less threshold colours **all** cells of that measure — as soon as the client builds the query
  itself (editor reload, UI save), not only the columns you meant.
- To restrict a threshold to some columns: give the threshold the filter
  (`COL = <member key>`, one threshold per member; a multi-member filter is **untested** with `selectedDimensions`) **and** set
  `selectedDimensions` to `["[{\"datasetId\":DS},{\"dimensionId\":\"COL\"}]"]` on the widget.
  ⚠️ **A bare dimension name (`"COL"`) did not work — it must be the entity-id string.**
- Several story thresholds for one measure, each with its own filter, are expected to work the same way
  **[inferred]**; this was tested only with identical bands per column (≥0 green / <0 red), not with different
  ranges per column set. The earlier statement "one threshold set per measure
  story-wide, further ones are ignored" is true for filter-less thresholds only.
- A threshold carries one range list, and its filter scopes it by column member as above. A "good
  direction" that varies **by row** (cost vs revenue, negative-signed cost lines) was not expressible in
  our tests; whether a row-member filter combined with `selectedDimensions` would do it was not tried
  **[untested]**. Values that round to zero but carry a sign (`-0,0`) fall into the negative band.

How this was misread, in order — useful as a checklist of *wrong but plausible* diagnoses:

1. *"The threshold is saved but the table shows no colour; the client discards filtered cells."* —
   wrong: the widget binding had `selectedDimensions:[]`.
2. *"Filter-less thresholds colour only the right columns."* — an artefact of a cached persisted query
   that happened to carry `EvaluateOn` for those columns; after any UI save or an editor-mode reload the
   cache was rebuilt from filter-less thresholds and **everything** turned red/green.
3. *"A user saw no colouring at all."* — filtered threshold + `selectedDimensions:[]`, e.g. after a
   UI save from a tab whose state was filtered.

## 3. The first-request problem (stories with scripts, and cold deep links)

Observed **[observed]**, in this order:

1. *"Scripts disable thresholds."* — incomplete. Measured by bisecting throw-away stories: **even a
   single global script variable with no event code** makes the *first* data request of a story go out
   **without** `Exceptions/Threshold`; a second request carries them. Raw measure or calculation, start
   page or reached by click, every script building block behaved the same. Cause **[hypothesis, read from
   the client bundle: `thresholdsToInitializeMap` / `initializeThresholdsForExistingQueryModels`]**: the
   first request is built before the threshold definitions are bound to the query models.
2. *Workaround:* `Application.refreshData();` in every page's `onInitialization`. The toolbar's refresh
   button does **not** help. On pages with many data widgets `onInitialization` can be too early
   (race: the requests carried no thresholds) — start a timer (`<RefreshTimer>.start(2)`) and call
   `Application.refreshData()` from its `onTimeout`. Both variants also fixed deep links to non-start
   pages. Cost: every page queries twice (the request count roughly doubles) and data arrives later; the second
   round came noticeably after the first (the timer is not the cause — a very short timer behaved identically;
   `onInitialization` fires after the page is built).
3. *Negative:* `partialLibraryLoading:false`, `loadInvisibleWidgets`, `uqmRemoteSystemNames` and the
   refresh button did nothing; `supportsBatchQuery:true` makes data stop arriving (asynchronous InA batch hangs).
4. *Real fix (preferred, also for story without any script):* persist the **active exception references in
   the saved query model** (§2, item 3). The generator had copied an *empty* `FormulaExceptionManager` from its
   template; with an empty manager the implicit late binding depends on entry path and timing — also in
   stories with no script, which is why "script ⇒ no traffic lights" was never a necessary condition.
   After persisting the references (for exactly the chosen story thresholds, per widget), all tested measure
   bindings in the generated stories of one build rendered coloured directly and after click navigation, cold, no
   refresh pattern, scripts or not. For generated stories the refresh pattern is now only a historical
   workaround; for stories authored in the UI, check the `FormulaExceptionManager` first and fall back to the
   refresh pattern if it does not help (not tested on UI-authored stories).
5. *Proof standard:* **capture the request.** A screenshot is ambiguous (the colour might come from the
   second request); the data request must contain actual `Exceptions[]` with `Threshold[]`.
   ⚠️ InA *capability*/result flags (`Exceptions:true`) and Top-N `Threshold` entries are false positives.
   The request capture decided in minutes what screenshots had left open.

## 4. How a widget shows it **[observed]**

- **Numeric point:** the value takes the threshold colour — only if **no own font colour** is set.
- **Bar/column chart:** bar colour by band — only without `colorScheme.paletteDesc` / `measureSync`
  colour. Hide the "OK/Critical" legend with `properties.thresholdLegend.visible:false`.
- **Table:** `themeOverrideSettings.thresholdStyle` 0 symbol, 1 coloured value, 2 background; symbols
  only with `stylingTemplate:"tablestyle"` (absent with the default or template styles).
- Percent measures: thresholds act on the stored **fraction** even if a calculation displays `×100 %`.
- The table's measure must be explicitly selected in the builder ("At least 1 measure required"); a
  table whose measure was only implied got a threshold saved by the UI but **no binding** — the UI does
  not create `userPreferences.threshold` for it.

## 5. What is fragile, and how to keep it

- `persistedUqmQuery` is a cache the server regenerates on write and the UI regenerates on save. Anything
  that depends on its *content* (not on the widget binding and `ffQuery`) breaks at the next save. After the
  binding+`ffQuery` fix, UI save from the editor kept `selectedDimensions` and filters intact (tested:
  save, view reload, edit reload, all consistent).
- **Do not** re-create or edit thresholds in the *Conditional Formatting* panel and do not press *Apply* on
  the table afterwards — the UI resets `selectedDimensions` (effect untested). Keep a script that rewrites
  thresholds + binding + `FormulaExceptions` idempotently (backup → fresh `getContent` → write) so a reset is
  one command.
- An editor tab that was loaded before your API write will overwrite it on save. Reload without saving.
- Derive the column keys from the data, not from labels: dimension keys carry sort prefixes
  (`<NNNN> <label>`), and the same label repeats across column groups — resolve keys with a live InA query and abort when a key does not exist. A threshold filter
  naming a column another report also uses will colour that column there too (filters are not
  report-bound).
- Data-driven rather than hand-set: when a per-column flag is maintained in the reporting metadata,
  derive the thresholds from it by rule, generate one threshold per key, and verify against live keys.

## 6. Scripts cannot do it

[documented, API reference 2026.15 and a full-text scan] There is **no scripting API for conditional
formatting of tables** (`Table.*` has number-format methods — decimals, scale, display unit, per
measure — but no threshold/rule/cell-format methods; no `applyConditionalFormat`, `getThreshold`). Script-driven
traffic lights are only possible as shapes/text with CSS classes next to the table — impractical for
a table of a few hundred cells. And introducing a script solely to set formats makes the first-request problem (§3) worse.

## 7. Verifying colours

Read cell colours from the rendered DOM (shadow-DOM walk, computed colour of the value elements) in view
mode, in your own tab, **both** after a cold deep link and after navigating by click; then again in a
freshly loaded **edit** mode; then after a UI save and a reload. That is four states — each one has
once been the only state that failed.

## 8. Model-driven alternatives (researched, mostly untested)

Question: can traffic lights, per-row decimals and units come *from the Datasphere analytic model*
instead of the story?

- **Exceptions from the model:** no evidence found. The InA requests we see carry thresholds built *by
  the SAC client from story thresholds*; a model-side equivalent of BW query exceptions is not documented
  anywhere we could read. **[hypothesis: it does not exist]** — a gap, not a negative proof.
- **Measure formatting from the model:** unit/currency come dynamically from the unit column
  (`@Semantics.amount.currencyCode`, `@Semantics.quantity.unitOfMeasure`). Whether decimals/scale set on a
  model measure become the default format of a story column is untested. What *is* known: a computed
  DECIMAL column without a scale is deployed as scale 0 and SAC then rounds every record before
  aggregating (`../datasphere-sac-field-guide/DSP_KNOWLEDGE.md`).
- **Text from the model works** (`@ObjectModel.text.element` on a key), after a page **reload**
  (metadata cache). Extra attributes (label, decimals, unit, traffic-light flag) are visible in the model
  but cannot be bound to format or threshold.
- Patterns, ranked by effort **[hypothesis]**: (a) a *status measure* (−1/0/+1 computed in the model from
  flag × good direction) with one filter-less threshold — avoids the scoping mechanics and moves the logic
  into the model, at the price of an extra column that colours its own cell, not the value cell
  (`isCrossCalcThreshold` exists in the format, behaviour untested); (b) one measure per format group
  (0 decimals / 2 decimals / percent) with null suppression; (c) table **formatting rules**
  (`formattingRuleProc` / `adhocStyleRules` in the table entity — exists, can be a large share of a
  table-heavy story, binding to attributes and live-model suitability unknown); (d) pre-formatted text
  column — solves decimals and units, loses numerics (sorting, totals, export, thresholds); (e) a custom
  widget table — last resort.
