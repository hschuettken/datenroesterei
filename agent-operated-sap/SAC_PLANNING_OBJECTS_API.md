# SAC Planning — Objects as JSON: Create, Validate, Run, Read Back

> What data actions, multi actions, planning models, versions and planning-enabled story tables
> look like as stored objects, and how an agent creates, validates and runs them without the UI.
> Reverse-engineered from the front end, then
> verified live on disposable scratch copies. Unsupported internal layer — see `../datasphere-sac-field-guide/SAC_APIS.md` §6
> for the governance caveat. Builds on `../datasphere-sac-field-guide/SAC_KNOWLEDGE.md` §13 (authoring a data action), whose listing and validation
> statements have been corrected there (§13.4, §13.5). Field notes, no customer-specific information.
> Tags: **[observed]** live · **[js]** read from the front-end code, not run · **[documented]**.

## 0. TL;DR

- A **data action = `PLANNINGSEQUENCE`**, a **multi action = `MULTIACTIONS`**, a planning model = `CUBE`
  with subtype `PLANNING`, a calendar process template = `CALENDAR_TEMPLATE`. Each is a content-library
  resource (folder, rights, name) **plus** an object-manager object (`TYPE:<pkg>:<id>`, JSON).
  Allocations, value-driver trees and "analytic applications" are **not** resource types: an
  allocation is a data-action step (`ALLOCATION`), a VDT is the story entity `planningFlow`, an app is a story.
- **Create:** `objectmgr createObjectOfType`; **change:** `objectmgr updateObject`. The server
  **compiles advanced formulas itself on save** — the client delivers only `scriptContent`.
- **Validate headless:** `objectmgr callFunction ["PLANNINGSEQUENCE","validate",[…]]` returns
  syntax/semantic errors **with line numbers and stores nothing** (`../datasphere-sac-field-guide/SAC_KNOWLEDGE.md` §13.5). Use
  it as the agent's loop; the editor reload remains for UI-only checks.
- ⚠️ `updateObject` **saves invalid scripts** (HTTP 200; only `extended.maxSeverity:"E"` says so).
- **Listing exists:** `contentlib searchAllResources` with `resourceTypes:"PLANNINGSEQUENCE;MULTIACTIONS"`
  (`;`, not comma) returns them server-side filtered (`../datasphere-sac-field-guide/SAC_KNOWLEDGE.md` §13.4).
- **Run:** a multi action via the **public API** (`POST /api/v1/multiActions/<pkg>:<id>/executions`);
  a data action directly via `objectmgr callFunction` (§2). Prefer the multi action — documented, stable, status endpoint.

## 1. The calling conventions behind the verbs

- The front end's generic service proxy maps JS arguments **positionally** onto `data:{p1,p2,…}` (until the
  first callback): `readObject {p1:{type,name,package}, p2:false, p3:{bIncludeAdditionalData:true}}`,
  `createObjectOfType {p1:type, p2:definition, p3:options}`, `updateObject {p1:obj, p2:version, p3:definition, p4:options}`,
  `listObjects {p1:type,…}`.
- `callFunction` takes **both** forms: array `data:[target, fn, args]` (data-action editor) and
  `data:{p1:target,p2:fn,p3:args}` (multi-action designer). `target` is the object type or an object id.
- Services outside `epm/`: `POST /sap/fpa/services/rest/fpa/<svc>?action=<a>` with `{action,data}` (e.g. the
  calendar); REST-style paths `/sap/fpa/services/rest/v1/{internal|public}/…`; the public API `/api/v1/…`
  with its **own CSRF token** — two CSRF worlds, using one for the other = `403` (`../datasphere-sac-field-guide/SAC_APIS.md` §2).
- Error text language flips between German and English depending on the session.
- `objectmgr` `metadata.description` is sometimes the name, sometimes the description, sometimes the object id —
  read name and description from the resource row (`getContent`).

## 2. Data action (`PLANNINGSEQUENCE`)

```jsonc
{ "version": "<schema version>",            // identical in all objects; server migrates on load
  "defaultCubeId": "<modelId>",             // REQUIRED: target model (id without package)
  "name": "DA_…", "description": "",
  "parameters": [ <Parameter> ],            // REQUIRED: at least the target-version parameter
  "planningSteps": [ <Step> ],              // order = execution order
  "isSample": false, "isTemporary": false }
```
**Parameter:** `{displayKey, displayName, inputType:"PROMPT"|"FIXED", type:"MEMBER"|"DOUBLE" (number; value is a string),
cubeId:null (= default model; set for another model's parameter), dimensionId, hierarchyName, hierarchyLevel:"LEAF"|"ANY",
allowAllMember, cardinality:"SINGLE"|"MULTI", value:{memberId,hierarchyName} (SINGLE: singular `memberId`) |
{memberIds:[],hierarchyName} (MULTI), isTargetVersionParameter:true}` — exactly one target-version parameter. The version
dimension's id differs per model; take it from the model's `dimensions[type=VersionDim]`. Script reference
`%displayKey%`; in other steps `{paramRef:"displayKey"}`.

**Step types** (`SCRIPT` dominates in practice, then `COPY`, `CROSSMODELCOPY`, `NESTED_SEQUENCE`, `ALLOCATION`,
`DELETE_FACTS`, `CONVERSION`; some steps `disabled:true`). Common member-context shape:
```jsonc
"sourceContext": {
  "<dim>": {"memberId": {"paramRef": "TargetVersion"}, "hierarchyName": null},      // parameter
  "<dim>": {"memberIds": ["A_1"], "hierarchyName": "parentId"},                    // fixed members
  "Date":  {"memberIds": [["(all)","2026"],["(all)","2027"]], "hierarchyName": "YQM"} // time: PATH arrays
}
```
- ⚠️ **Time members are path arrays** (`["(all)","2024","H1","20241","202401"]`) in data-action contexts,
  multi-action parameters and allocation rules; the hierarchy name sits beside them.
- `SCRIPT`: `{panelType:"TEXTUAL"|"VISUAL", isVisualPanel, scriptContent:"<source>", visualFormulasData, memberFilter}`.
  The server adds `sqlContents` (the script is compiled to HANA stored procedures, one per statement),
  `runtimeContext`, `runtimeValidationContext` — **never write these**. Editor state (`visualContent`,
  `scriptControlsStatus`, …) can be omitted; the editor adds it and marks the object "changed" (`*`), saving not required.
- `COPY`: `{sourceContext, copyRules:[{dimensionId, source:{hierarchyName,memberId}, target:{hierarchyName,memberIds}}],
  writeMode:"OVERWRITE"|"APPEND", copyFactor:"1"}`. The copy factor is a native scaling operation (no script
  interpretation); it can be a number parameter at run time. [documented]
- `CROSSMODELCOPY`: `{sourceCubeId, sourceContext (source version REQUIRED), writeMode, mappings:{<targetDim>:{sourceDimensionId,
  autoMappingStrategy:"IDENTICAL_NAMES"|…, completionMode:"MANUAL"|"IGNORE"|"DEFAULT", memberMappings, defaultMember}}}`.
  ⚠️ `completionMode:"MANUAL"` fails (`E0302013`) when the source holds a member the target lacks. **Keep that
  failure as the default**: map the missing members (`memberMappings`/`defaultMember`) or fix the target
  master data. `IGNORE` silently drops the source rows of those members, so use it only with explicit
  approval of the exclusion list and a reconciliation of totals afterwards (source vs target, per version).
- `ALLOCATION`: embedded structured allocation `{keepSource, overwriteTarget, iterations, sourceDimensions,
  driverDimensions, targetDimensions, referenceDimensions, allocationRules[{source,driver,target}], targetBookingAccount}`.
  There are no separate allocation-process objects (`../datasphere-sac-field-guide/SAC_KNOWLEDGE.md` §6).
- `DELETE_FACTS {deleteMode}`; `CONVERSION {conversionRules[]}`; `NESTED_SEQUENCE {nestedSequenceId:"PLANNINGSEQUENCE:<pkg>:<id>", parameterValues[]}`.

**Required vs derived on create [observed]:** required — `version`, `defaultCubeId`, `parameters` (target version),
`planningSteps[]` with `id` (uuid), `name`, `description`, `stepType` + type fields; for `SCRIPT` also `panelType`,
`scriptContent`, `visualFormulasData`, `memberFilter`, `isVisualPanel`. Omit `id` of the object (server assigns).

### Create, change, validate

```python
# create → {id:{type,name,package}, version:1, extended:{maxSeverity:"V"|"E", validationResult}}
call("objectmgr","createObjectOfType",{"p1":"PLANNINGSEQUENCE","p2":sequence_without_id,
     "p3":{"resourceOptions":{"target":{"parentResourceId":<folder>,"name":"<scratch-prefix>_…","description":"…"}}}})
# change (replace, not patch) — on a scratch copy first; send the version you just read
cur = call("objectmgr","readObject",{"p1":{"type":"PLANNINGSEQUENCE","name":<id>,"package":<pkg>},"p2":False,"p3":{}})
backup(cur)                                   # timestamped copy of the stored definition
call("objectmgr","updateObject",{"p1":{"type":"PLANNINGSEQUENCE","name":<id>,"package":<pkg>},
     "p2":cur_metadata_version,"p3":sequence_without_id,
     "p4":{"resourceOptions":{"target":{"name":…,"description":…}}}})   # abort on a version conflict, never retry blindly
# validate, nothing stored
call("objectmgr","callFunction",["PLANNINGSEQUENCE","validate",
     [{"scope":"DESIGNER","sequenceMetadata":sequence,"loadScriptContents":False,"bDefaultCubeChanged":False}]])
```
- A new object lands in the tenant's current namespace; the folder is `parentResourceId`. "Save as" in the UI uses
  `target.copiedSourceObjectId`; passing that in `createObjectOfType` was accepted and produced a new object with the
  source's content [observed].
- `updateObject` with `p2:<metadata.version>` and no `p4` is the older form; both work. A variant with
  `p2:-1` and `p4:{ignoreVersion:true}` also exists in the front end [js]: it **bypasses the concurrency
  check and can overwrite another editor's changes**. It is not needed for the flow above. If an endpoint
  genuinely requires it, read the object immediately before, compare the version with your base, and abort
  if it moved. Run `validate` before saving, and read the object back and diff it afterwards.
- The validation result: `sequenceMessages`, `stepMessagesByStepId{<stepId>:{<code>:[{line,severity,start,stop,message{code,args}}]}}`,
  `parameterMessagesByScope`, `executionConfigurationMessages`; `extended.maxSeverity` `"V"` valid / `"E"` error.
  (A parse error hides the semantic errors behind it, `../datasphere-sac-field-guide/SAC_KNOWLEDGE.md` §12.)
- After any API write, **reload open editor tabs** and don't save from them (`../datasphere-sac-field-guide/SAC_APIS.md` §6).

### Running a data action directly [observed]

```
objectmgr callFunction ["PLANNINGSEQUENCE:<pkg>:<id>","execute",
  [ {syncMode:true, localCurrency:"", autoPublish:{enabled:false,filterOutReadOnlyFacts:false},
     planningArea:{type:"Default"}, variables:[], requestId:<uuid>, debugSessionId:null, mdsVariables:[]},
    {},                                    // 2nd argument must NOT be null ("oInfo is null")
    [ {id:{displayKey:"TargetVersion",scope:null}, value:{memberId:"<TARGET_VERSION>", hierarchyName:null}} ],   // numbers: value:"3"
    [] ]]
```
2–4 s per action. `executeFromUI` returns only the preparation (`hasUnconfiguredParameters`). The example
targets a **private** version (`private.<…>`, or `<TARGET_VERSION>`): run actions on private copies first. ⚠️ **Side
effects:** a run without auto-publish on a **public** version leaves the caller's *public edit mode* open
(`../datasphere-sac-field-guide/SAC_KNOWLEDGE.md` §12), and **auto-publish publishes every unpublished change of the
target version, not just this run's** (`../datasphere-sac-field-guide/SAC_KNOWLEDGE.md` §7.2) — including edits made
outside the action. Choose auto-publish deliberately, and only on a version you own.

## 3. Multi action (`MULTIACTIONS`)

```jsonc
{ "publicAPIAccess": true,                  // REQUIRED for /api/v1/multiActions
  "parameters": [ {"id":"TargetVersion","inputType":"PROMPT"|"FIXED","type":"MEMBER"|"NUMBER"|"STRING",
                   "sourceType":"SINGLE_MODEL"|"CROSS_MODEL","cubeId","dimensionId","level":"LEAF"|"ANY",
                   "cardinality":"SINGLE"|"MULTIPLE","parameterIndex":0,"value":null|{memberIds:[[…path…]],hierarchyName}} ],
  "multiActionTasks": [ { "id":"<uuid>","name","taskType":"DATA_ACTION"|"DATA_IMPORT"|"DATA_LOCK"|"VERSION_PUBLISH"|"SMART_PREDICTIVE"|"GENERIC_API",
                          "taskMetadata":[{name,value}], "taskFields":[…parameter assignment…],
                          "taskDependency":{"dependentTaskId":"$$STARTING_TASK$$"|"<previous task id>"} } ] }
```
(Help also lists PaPM and comment-management steps — eight step types in current versions [documented]; see
`../datasphere-sac-field-guide/SAC_KNOWLEDGE.md` §7.2.) The flow is a linked list through `taskDependency` (exactly one start task).
`taskFields[].fieldName` = the data action's parameter `displayKey`; assignment is a fixed `value`, a
`mappedParameter` (multi-action parameter) or nothing (the action's default).

- Type metadata: `DATA_ACTION` `dataActionId:"<pkg>:<id>"` (**without** the `PLANNINGSEQUENCE:` prefix; story
  triggers, by contrast, carry the full object id), `autoPublish:{enabled,filterOutReadOnlyFacts}`, `applyPlanningArea`;
  `DATA_IMPORT` `modelId|"$$ALL_SAC_MODELS$$"`, `mappingId`, `sourceType:"MODEL_IMPORT"|"MASTER_IMPORT"`;
  `DATA_LOCK` `modelId`, `targetState` (1 locked, 2 open, 4 restricted [hypothesis]), driving dimensions only as fields;
  `VERSION_PUBLISH` `modelName`, `publishType:"respect_warning"`; `SMART_PREDICTIVE` scenario/model/action ids;
  `GENERIC_API` connection, URL, method, headers, body, polling definition (inspected: no credentials in the object).
- **Create/change:** as for data actions, but the designer sets `bUseTempService:true` **inside the data and in `p4`**:
  `createObjectOfType {p1:"MULTIACTIONS", p2:{…def, bUseTempService:true}, …}`. A create returns **no validation result** — call
  `callFunction {p1:"MULTIACTIONS",p2:"validate",p3:[{id,checkLevel:"DEFINITION"|"EXECUTION"|"EXECUTION_CONFIG",validateSavedDefinition:false,multiActionDefinition}]}`.
  (A wrong argument shape only says `oUnsavedTemplateDefinitionJSON is null`.)
- **Run (public API) [observed]:**
  ```
  GET  /api/v1/csrf                               x-csrf-token: fetch → token
  POST /api/v1/multiActions/<pkg>:<id>/executions {"parameterValues":[
         {"parameterId":"TargetVersion","value":{"memberIds":["<TARGET_VERSION>"],"hierarchyId":null}}]}
       → 202 {"executionId","links":[{rel:"status",href}]}
  GET  /api/v1/multiActions/<pkg>:<id>/executions/<executionId>
       → {"executionId","status":"successful"|"failed"|…,"utcStartDate","executionResult":{"messages":[…]}}
  ```
  Parameter traps: `"value":"public.Plan"` → `501000508` wrong type; `memberIds` without the `value` envelope →
  `501000516` "no parameters defined"; ⚠️ **`{"memberIds":[…]}` without `hierarchyId`, or with `hierarchyName`, starts the run and then the
  *data-action step* fails** ("no hierarchy specified for parameter TargetVersion"). Number parameters
  `{parameterId,value:<number>}`. A multi action with all fields fixed runs with `{"parameterValues":[]}`.
  Who may start it (`403` vs `404`) and why a technical client cannot: `../datasphere-sac-field-guide/SAC_KNOWLEDGE.md` §7.5, `../datasphere-sac-field-guide/SAC_APIS.md` §1.2.
  Each step commits separately; a failure stops later steps, finished ones stay.


## 4. Models, dimensions, versions

- **Model content** (`getContent.cdata`): `type:"Planning"`, `planningTimeDimension`, `leadingStructure` (`Account` for account
  models, `CustomDimension1` for measure models), `dataLockingEnabled`, `dimensions[]` (types `VersionDim`, `TimeHANA`,
  `Account`, `Generic`, `OrgUnit`; local dimensions vs public ones by package), `measures[]`, `categories[]`
  (`Actuals|Budget|Planning|Forecast|Rolling Forecast`), `epmModelName`/`epmQuerySourceName` (`/<pkg>.<m>/<m>_qs` — the core of
  the story dataset id), `capability{…}`.
- **Create a model headless [observed]:** `fpa/dimension createWithResource` (one per dimension, **asynchronous** — wait on
  `readObject DIMENSION`) → `fpa/member update` → `fpa/model createDesignTime` (asynchronous — poll `getContent`). Change:
  `fpa/model updateDesignTime` (`isNew:false` for existing columns, `version` = `readObject.metadata.version`). One recorded UI
  call per verb is enough to learn the shapes (`SAC_BROWSER_AUTOMATION.md` §9).
  - Parent-child hierarchies in `member update`: parents before children; **the root has hierarchy field `""`**.
  - A time dimension needs `fromYear/toYear`; the imported date `YYYYMM` must lie inside.
  - Version members are created with `fpa/member update` on the version dimension (`ID:"public.<N>"`, `VERSION`, `CATEGORY`,
    `CURRENCY_CONVERSION_CATEGORY`). ⚠️ `_DESCRIPTION` must not contain `/` (empty HTTP 500).
  - Data locking: the flag via `updateDesignTime`, driving dimensions via `DATALOCKING updateDataLockingOfModel`;
    **`updateDesignTime` resets them**, set locking last.
- **Facts in/out:** Data Import API (`POST /api/v1/dataimport/models/<m>/factData` → `/jobs/<id>` → `/validate` → `/run` → `/status`;
  mapping column→column, **numbers as strings**) and Data Export (`GET /api/v1/dataexport/providers/sac/<m>/FactDataAggregation?$select=…`).
  Export calls cost about 1 s each on the tested workload (not a size-independent guarantee) — 6 versions × 4 queries
  ≈ a minute. A round-trip job (SAC → warehouse) needs a per-version fingerprint, a staged load validated for
  completeness before the delete+insert per version in one transaction, and a three-way equality check
  (SAC aggregation = table = view); what must not enter an additive view: `../datasphere-sac-field-guide/SAC_KNOWLEDGE.md` §12.
- **Versions** [observed]: list `GET /sap/fpa/services/rest/v1/internal/models/<m>/versions`
  (`id:"public.<Name>"`, `isInPublicEditMode`, `category`, `operations{…}`; other users' private versions are invisible).
  Actions `POST …/models/<m>/version-actions/<action>`: `start-public-edit|save-public-edit|discard-public-edit {versionId}`;
  `copy-to-private {sourceVersionId,description,versionName}` → `private.<id>_<USER>.<name>`;
  `publish-to-new {sourceVersionId:<private>,description,versionName}` → a new `public.<name>` and **consumes the private
  version**; `publish-to-existing {sourceVersionId,targetVersionId}` (**overwrites the target public version** — scratch models only, or with the owner's OK); `publish-dry-run` answers "not implemented"; a public
  version can never be published "to new".
- **Version deletion** has no API we found; it is a version-management dialog in a planning-enabled story in view mode
  (`SAC_BROWSER_AUTOMATION.md` §8). The version dimension is read-only in the modeller.
- A dimension with validation errors (properties/hierarchies marked red) **blocks saving any edit** to it, including an
  unrelated member delete; the detail message is not exposed in the DOM. A likely cause is a hierarchy and a property
  with the same name differing only in case [hypothesis]. Fix the dimension first.

## 5. Planning in stories

- **Data-action trigger** (`PlanningSequenceTriggerWidget` → entity `planningSequenceTrigger`): parameters per entry
  `{id:{displayKey,scope:null}, value:{memberId,hierarchyName}, inputType:"FIXED", useDesignerValue:false, isPermanent:true}`;
  value sources: fixed member, a page input control (`planSeqInputControlValueProvider`), a story filter
  (`planSeqStoryFilterValueProvider`). With `useDesignerValue:true` on all parameters no dialog opens; otherwise the story asks for
  the unset ones. `executionSettings{currency, autoPublish, applyPlanningArea}`. Fixed scenario numbers are simplest as a
  multi action clone with `value` instead of `mappedParameter`.
- **Multi-action trigger** (`multiActionsTrigger`): `taskMetadata[selectedMultiActionsId = full object id, …]`, `taskFields` with
  `serializedValueProviderState`.
- **Script objects:** `planningSequenceGadgets[]` (`DataAction_1.execute()`, `setParameterValue`), `multiActionGadgets[]`
  (`MA.setParameterValue(id, v)`, `MA.executeInBackground(name)`, event `onExecutionStatusUpdate(status, executionId, executionName, message)`).
  Member parameters set from script need the **model format** (`setParameterValue("P_Plant", "[Plant].[Hier].&[1200]")`); the bare
  `"1200"` fails with `NOTFOUND1200`; fixed fields inside the gadget take the plain id.
- **Input-ready tables** need two things (`SAC_STORY_FORMAT.md` §6): `planningAsExplicitStepEnabled` and the planning `persistedUdm`.
  Cell entry in the UI: single click selects, double click opens the editor, Enter commits; the change sits in the public version's
  edit mode until "publish data" or an auto-publishing data action.
- **Not working from script [observed]:** `Table.getComments().addComment/getAllComments` (script error, nothing stored);
  `Application.sendNotification` returns `false`; `Table.onResultChanged` (its first firing) and page `onInitialization` can come before table
  data is usable. One readiness pattern: evaluate in `onResultChanged` and guard on a non-empty `getResultSet()`
  (wait for the next tick otherwise; results can also exist *before* the handler is registered, so check once in
  `onActive`/`onInitialization` too, `../datasphere-sac-field-guide/SAC_SCRIPTING.md`, "The filter contract", *Timing*). A timer is no
  substitute for reading data: its `onTimeout` cannot reach any widget (`SAC_SCRIPTING.md` §2.1); use it only for
  app-level actions such as `Application.refreshData()`. Read a lock state with `Table.getPlanning().getDataLocking().getState({…a valid cell of the table…})`
  (otherwise "selection contains an invalid cell") and compare with `DataLockingState.Locked`.
- Script dialect limits (single-argument `numberToString`, event-wide `var`, array literals): `../datasphere-sac-field-guide/SAC_SCRIPTING.md` §1.
  `getResultSet()` returns only booked cells (`rs[i]["Plant"].id/.description`, `rs[i]["@MeasureDimension"].id/.rawValue`).
- **Run time of data actions**: a measured overhead of roughly 1.5–2 s per step and per action on the tested workload (not guaranteed to be size-independent) — `../datasphere-sac-field-guide/SAC_KNOWLEDGE.md` §12.
- Registering a custom widget JSON through the UI dialog can be automated by setting the file input from a `DataTransfer`
  (no local file path needed); a manifest with URLs needs no zip.
