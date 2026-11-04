# SAP Datasphere Knowledge — Architecture, Modeling & Field-Tested Practices

> Field reference for SAP Datasphere (DSP) development, compiled from SAP official
> documentation and productive project experience across several implementations.
> Every non-obvious behaviour documented here has been verified against a live tenant.
> Field notes from productive SAP Datasphere / SAP Analytics Cloud work.
> No customer-specific information.

**Modeling** — §1 architecture · §2 artifact types · §3 view design patterns ·
§4 HANA SQL quirks in DSP · §5 persistence & the Data Viewer · §6 space design ·
§7 data integration · §8 performance · §9 security · §10 deployment · §11 mistakes checklist ·
§12 associations, texts, semantic types & hierarchies · §13 design rules from the field ·
§14 persisting with transformation flows (delta, watermark, memory budget)

**Programmatic access** — see the companion file **`DSP_PROGRAMMATIC_ACCESS.md`** —
OAuth, CLI, consumption APIs, Open SQL Schema, writing data, design-time & monitoring APIs,
transport & content packages, Datasphere ↔ SAC, browser-driven automation

---

## 1. Architecture: the 4-Layer Model

```
┌─────────────────────────────────────────────────────┐
│ Layer 4: Consumption                                │
│   SAC stories, OData clients, BI tools              │
├─────────────────────────────────────────────────────┤
│ Layer 3: Semantic / Business Layer                  │
│   Analytic Models, KPIs                             │
├─────────────────────────────────────────────────────┤
│ Layer 2: Integration / Harmonization                │
│   Views (Fact + Dimension), Data Flows              │
├─────────────────────────────────────────────────────┤
│ Layer 1: Staging / Raw                              │
│   Replicated tables, Local Tables (no transforms)   │
└─────────────────────────────────────────────────────┘
```

SAP's guiding principle: **modular modeling** — master data modeled once, reused via
associations.

### Naming convention (layer-prefix pattern, proven in practice)

| Prefix | Meaning | Example |
|--------|---------|---------|
| `01_LT_` | Local Table (replicated) | `01_LT_KNVH` |
| `01_RT_` | Remote Table (live federation) | `01_RT_KONP` |
| `01_RF_` | Replication Flow | |
| `02_RV_` | Relational Dataset (SQL view, staging/integration) | `02_RV_CONDITIONS` |
| `02_MD_` | Master Data / Dimension view | `02_MD_D_CUSTOMER` |
| `02_HV_` | Helper / persisted view | `02_HV_PLAN_HIERARCHY` |
| `03_FV_` | Fact view (output layer) | `03_FV_PLAN_PRICES` |
| `03_MD_` | Master data view (output layer) | `03_MD_MATERIAL` |

Numbered folders per layer (`01_Inbound`, `02_Transformation`, `03_Outbound`, `99_Testing`)
keep the Data Builder navigable at scale.

---

## 2. Artifact Types & When to Use Them

### Integration / replication

| Artifact | Use when |
|----------|----------|
| **Replication Flow** | Initial + delta load from SAP ECC/S4. Auto-generates the Local Table. |
| **Data Flow** | ETL/ELT: complex transformations, file → table, filter+union patterns |
| **Local Table** | Target of replication/data flows; source of truth for raw data in DSP |
| **Remote Table** | Live federation without replication. Slow — use sparingly. |

### Views

| Artifact | Semantic usage | Use when |
|----------|----------------|----------|
| **Relational Dataset** | None | Intermediate joins/staging — no analytical consumption |
| **Fact View** | Fact | Transactional data — measurable KPIs |
| **Dimension View** | Dimension | Master data with a key |
| **Text View** | Text | Labels/descriptions for dimension keys |
| **Hierarchy View** | Hierarchy | Parent-child data for drill-down |
| **SQL View** | any | Custom SQL logic — most flexible |
| **Graphical View** | any | Visual join builder — good for simple joins, harder to debug at scale |

### Semantic layer

- **Analytic Model** — the current best practice for consumption.
- **Business Builder / Business Entities** — not the strategic path. SAP's direction for
  consumption is the Analytic Model, and new development should go there. (SAP Help still
  documents the Business Builder as a supported feature, so treat this as guidance on direction,
  not as an announced end of life — check the lifecycle status for your release before making it
  an argument in a decision paper.)
- Graphical views expose **business names**, not technical column names — in SQL on top of
  them, quote the business name exactly.

---

## 3. View Design Patterns

### Star schema (recommended)

```
Central Fact View
    ├── Dimension: Customer
    ├── Dimension: Material
    ├── Dimension: Time (date spine / calendar)
    └── Dimension: Org Unit
```

### Master data pattern

1. Replicate source tables (`01_LT_` / `01_RT_`)
2. Harmonize columns in a Relational Dataset
3. Build a Dimension View on top (semantic usage = Dimension)
4. Share the dimension to all consuming spaces — share **finished products**, not building
   blocks

### "Best record per key" (validity periods, access sequences)

```sql
SELECT * FROM (
    SELECT *,
        ROW_NUMBER() OVER (
            PARTITION BY <business key>
            ORDER BY <priority> ASC, DATAB DESC   -- DATAB DESC is critical!
        ) AS RN
    FROM source_view
) WHERE RN = 1
```

**Critical:** when multiple validity periods exist per key, `DATAB DESC` (valid-from,
descending) must be the tiebreaker — otherwise stale records win non-deterministically.

### Date handling (SAP sources store dates as VARCHAR `YYYYMMDD`)

```sql
WHERE DATAB <= '20260101' AND DATBI >= '20260101'   -- string comparison is correct here
-- '99991231' = open-ended validity
WHERE DATAB >= '20220101'                            -- cut off ancient records
```

---

## 4. HANA SQL Quirks in DSP (non-obvious, all field-verified)

1. **`WITH` / CTE is NOT supported.** Symptom: `Mismatched input '<' expecting 'select'` plus
   a misleading "Your model seems to be empty". Convert every CTE into an inline subquery.
2. **`LIMIT` inside `UNION ALL` legs needs parentheses** around each leg.
3. **Every `UNION ALL` leg needs column aliases** — not just the first.
4. **`SELECT *` fails on cross-space references** — always list columns explicitly.
5. **Avoid `-->` inside block comments** — the parser can misread it even within `/* */`;
   use `=>`. Symptom is the same as the CTE error. (And `--` line comments have their own
   problem on the compile step — see #16.)
6. **Cross-space access requires sharing, and the reference is ONE quoted identifier** —
   write `"OTHER_SPACE.OBJECT"`, not the two-part `"OTHER_SPACE"."OBJECT"`. A 404 on a
   correctly spelled reference means "not shared in Space Management", not a SQL error — so
   check the spelling first, then the share.
7. **Technical names are immutable after the first save/deploy** — plan naming upfront.
8. **No `DUMMY` table.** DSP validates every identifier against the space repository, so the
   classic HANA `SELECT 1 FROM DUMMY` fails with `Entities DUMMY cannot be found in the
   repository`. Need a one-row source for literals? Use an existing table with
   `WHERE <key> = '<known value>'`.
9. **No `VALUES` row constructor** and **no `UNPIVOT`.** Wide-to-tall conversions are written
   as *n* `UNION ALL` legs, one per source column.
10. **No `TOP n`** — `LIMIT n`. **`STRING_AGG(DISTINCT …)`** is a syntax error.
11. **`CAST(0 AS DECIMAL(31,3))` is rejected** — `Artifact "DECIMAL" has not been found`. DSP
    resolves type names as repository artifacts in this position. Write the decimal literal
    instead (`0.000`); the `UNION` result type stays `DECIMAL`.
12. **Leading zeros in SAP key fields die silently.** Manual entry and CSV/spreadsheet round-trips
    turn `000000000000014993` into `14993` — and then *no join matches*. An `INNER JOIN` to the
    master data drops the row without a trace (downstream in SAC it surfaces as a
    "member does not exist" reject). Defend in the load view:
    `LPAD(TRIM("MATNR"), 18, '0')`, regardless of how clean the source looks.
13. **`SELECT *` on a wide table hides columns** — see the Data Viewer limits in §5; read the
    real column list from the model (CSN) rather than from the preview grid.
14. **Programmatic edits to the SQL editor may not arm the Save button.** Any automation that
    sets the editor's value through its JavaScript API bypasses the UI framework's change
    tracking: the code is visibly there, `Save` stays greyed out, and nothing is persisted.
    Type through the keyboard, or go straight to `Deploy` (recent versions save+deploy in one
    step).
15. **`CAST(NULL AS DECIMAL(p,s))` inside a `UNION` leg breaks the CSN compiler**, not HANA.
    The deploy answers `CSN_COMPILATION_FAIL … Column <X> could not be resolved`, pointing at a
    column that plainly exists in the SELECT list. The SQL→CQN step renders the cast as a typed
    NULL literal, and the CSN compiler cannot resolve it inside a `SET` branch. Use the function
    form — `TO_DECIMAL(NULL, p, s)` — which compiles. In one chain of a dozen views this was the
    *only* difference between "deploys" and "does not deploy".
16. **`--` line comments break the SQL→CDS compile step.** The compile endpoint the editor uses
    (`/dwaas-core/cdssql/buildcqn`) answers `400 CDS compilation failed`: with a comment
    *before* `SELECT` it quotes the whole statement back and names no cause at all; with a comment
    inside the SELECT list it points at a word in the comment (`Extraneous ‹Identifier›`). HANA
    parses the same SQL fine, so a `DESCRIBE` succeeds and the column list is right — only the CDS
    step fails. Strip whole-line comments before deploying (a deploy script can do that, so the
    `.sql` files stay documented). Side note: the error echoes the entire statement, which eats
    any message budget — drop the echoed `sql` field before truncating a response, or you never
    see the real complaint.
17. **A join needs a column predicate.** A deliberate cross join written as `… JOIN x ON 1 = 1`
    compiles in the CQN step but is rejected at deploy. Join to a small real driver table on an
    actual column instead.
18. **A computed DECIMAL has no scale — and `scale: 0` makes SAC round every record.** Any
    arithmetic in a view yields a scale-less DECIMAL; `SYS.VIEW_COLUMNS.SCALE` reports `NULL`.
    A CSN generator that maps that with `int(scale or 0)` declares the measure as an
    **integer** — HANA still returns the full value, every SQL check passes, and only the client
    is wrong: SAC rounds *each record before aggregating*, so a column summing to `56.71` arrives
    as `37`, and a euro column of `56,714,887.60` as `56,714,873` — exactly `SUM(FLOOR(x))`. At
    million-euro totals the loss looks like a cent difference and goes unnoticed for years. Never
    map a NULL scale to 0; after deploying a fact, read the deployed CSN
    (`datasphere objects views read …`) and check `elements.<MEASURE>.scale`.

19. **A `CASE` guard does not protect a division.** `CASE WHEN d = 0 THEN NULL ELSE n / d END`
    still raises `304 division by zero undefined` on HANA — the engine may evaluate both
    branches. A single row with factor 0 can kill a whole report query, although that row is not
    even part of the result. Write **every** division as `n / NULLIF(d, 0)`,
    also behind a `CASE`. Highest risk: views that compute over *somebody else's* master data
    (rates, conversion factors) — a rate row with factor 0 exists in real data.  [field]

20. **What does deploy (checked, because the CTE/`VALUES` list above makes people expect
    more restrictions):** `ROW_NUMBER() OVER (PARTITION BY … ORDER BY …)`,
    `MAX/MIN(…) OVER (PARTITION BY …)`, `SELECT DISTINCT` over `UNION ALL` sub-selects and
    `CROSS JOIN` between views all compile and deploy in SQL views.  [field]

21. **A table function (SQLScript view) cannot read `DUMMY`/`SYS.DUMMY` either** — the same
    "only repository objects" rule as #8, with the message
    `depends on following missing objects: DUMMY`.  [probe]

---

## 5. Persistence Strategy

### When to persist

- Expensive CROSS JOINs (e.g. customers × materials × months)
- Views used as sources by many downstream views
- Any view whose preview takes >30 s
- Foundation views for SAC consumption

### How

View properties → enable **Data Persistence** → schedule or run manually. Downstream
virtual views on top of a persisted view are fast.

### Anti-patterns

- Persisting staging/intermediate views wholesale (wastes quota)
- Persisting views directly on remote tables (use Replication Flow + Local Table instead)
- Ignoring quota — monitor space storage; a single wide persisted cross-join view can be
  multiple GiB

### The preview trap

- **The Data Viewer runs the real query.** Previewing a view that scans a large fact
  (tens of millions of rows) inline — especially with cross-space joins — can hang the
  whole browser tab with no recoverable spinner.
- **Deploy does NOT run the query** — it only registers the definition. A view whose
  preview would hang deploys fine: skip the preview, deploy, then validate with small
  bounded queries (`WHERE <key> = …`).
- Persist intermediates first; persistence runs server-side and never blocks the UI.

### The Data Viewer is a preview window, not a query result

Three independent behaviours, none of which announces itself. **These are observations from live
tenants, not documented product limits** — the exact row and column counts depend on the release
and on how the grid is being read (an interactive user can scroll; a virtualised grid returns far
less to anything reading it programmatically). Re-verify the numbers on your release; the
*advice* holds regardless:

| Behaviour | Effect |
|---|---|
| only a small leading slice of rows is materialised (order of a few dozen) | you see the beginning of the result set, never the whole thing |
| only a limited set of columns is shown | `SELECT *` on an 87-column table surfaces a fraction — the ones you need may not be among them |
| **`ORDER BY` does not govern what you see** | the row order in the window has nothing to do with your query |

The third is the dangerous one because it looks like a data error: a query that deliberately
sorts the interesting rows to the top still shows an arbitrary slice, and the honest reading of
that screen ("the query returns nothing") is wrong. **Steer the Data Viewer with `WHERE`,
never with `ORDER BY`**, and always hold the reported total row count against the number of
rows displayed. Repeated runs of the same query occasionally return a null count and no rows —
a busy state of the preview pane, not a SQL error. Measure twice before drawing a conclusion.

### Persistence lifecycle — what invalidates what

- **Deploying the view itself with a structural change throws its persisted data away.** The
  task log shows `REMOVE_PERSISTED_DATA` immediately, and the Data Viewer silently switches back
  to the live view — numbers move without any logic change. A redeploy that leaves the column
  list and types untouched (annotations, associations, semantics) **keeps** the persisted data —
  measured across four full runs of ~200 views. The widespread "every deploy means re-persist"
  assumption costs unnecessary rework. A related measurement: persisting a *base* view sped up
  the drill-down built on top of it by ~40 % without materialising the big view itself — the
  gain is often one level below where you would put it.
- **Deploying an *upstream* view does NOT invalidate it** (verified by measurement). But the
  snapshot is then stale: after any upstream data change you must re-persist, or the view keeps
  serving the old state.
- **The first `PERSIST` right after a deploy tends to fail** — reproducibly, after 5–7 seconds,
  with no detail message and no locks held. The immediate retry succeeds. The likely cause is a
  background cleanup of the previous persisted table. ⚠️ Watch the follow-up activity: a failed
  run can be followed by `CANCEL_PERSISTENCY`, which **unschedules persistence altogether**. The
  view keeps working — virtually — and you only notice when queries take minutes instead of
  seconds.
- **Check the persistence timestamp before every downstream extraction.** An extract run against
  stale persisted data is indistinguishable from a load failure: zero rejects, correct keys,
  green job, just too little data. The diagnostic signature is a *uniform factor* across all
  nodes of a distribution with unchanged proportions — the split is intact, the base is old.

### A persisted view is a snapshot with no owner

A persisted view shows the state of its **last run** — not of its sources. If nothing schedules
that run, the view keeps serving an old state with no error, no warning and a green tick. A
persisted view can serve a snapshot weeks old while a report side calculates on it;
**a large share of the rows may be missing**. Nobody
had changed anything, which is exactly why nobody looked.  [field]

The rule: **persisting a view means three things, not one** — a task chain with a `PERSIST`
node, a schedule on that chain, and a freshness check that compares the snapshot age against a
maximum (a monitoring endpoint, `DSP_PROGRAMMATIC_ACCESS.md` §2.2). A view for which you
will not build all three should stay virtual.

Pattern for the refresh chain:

- only `PERSIST` nodes (`taskIdentifier {applicationId: VIEWS, activity: PERSIST, objectId}`),
  run in parallel when the views do not depend on each other, hourly is plenty;
- **no `REMOVE_PERSISTED_DATA` in front of the `PERSIST`.** A new persist replaces the old
  snapshot; a remove-then-persist that fails midway leaves the view without a snapshot (virtual,
  or empty if the chain stops) instead of a stale one — worse, because it looks like a data loss;
- a maximum age for the check of roughly **twice the schedule interval**.

### Tooling that deploys must handle persistence itself

Datasphere discards the snapshot when the **structure** of a persisted view changes. The lifecycle
list above says the task log of that deploy shows `REMOVE_PERSISTED_DATA`; in other runs the drop
was not reported anywhere we looked — **verify on your release** which of the two you get. A deploy
script that does not look at persistence ends up with a view that has no matching snapshot, or
with an orphaned one. Observed workable rule for generated deployments: before deploying, list
which of the run's views are currently persisted; deploy; check whether the snapshot survived;
persist again where needed (plus everything that a refresh chain maintains), **retrying once on
the typical first failure**, then check that the follow-up activity is not `CANCEL_PERSISTENCY`
and that the snapshot timestamp is fresh.  [field]

Lifting persistence before the deploy is the exception, not the rule: use it only for bulk runs
where structural changes cannot be told apart, in a maintenance window, with a restore path you
have tested. Between lift and re-persist the view is virtual (slow, not empty), and the
re-persist runs into the first-`PERSIST` failure above. A deploy *without* a structural change
keeps the snapshot, so for those lifting only costs rework (measurement above).

### Scheduled runs need a live consent

A task chain that runs under a schedule needs the **scheduling consent** of the owning user
(`datasphere tasks consent get`). When it has lapsed, *every* node fails at once with
`FAIL_CONSENT_EXPIRED` (sub-status `512`) — **also a manual run via the CLI** — and the
persistence monitor shows `replicationState: E` on the persisted views. Nothing else is wrong.
Renew with `datasphere tasks consent give`; the consent is valid for twelve months in the tested
release, so put the renewal date in a calendar.  [field]

---

## 6. Space Design

### Patterns

- **A — single space:** all objects in one space. Small datasets, one team, quick start.
- **B — source/semantic split (recommended default):** `DATA_SPACE` (replication +
  integration views) → share into `ANALYTICS_SPACE` (semantic layer, SAC consumption).
- **C — multi-tier (enterprise):** STAGING → INTEGRATION → SEMANTIC → CONSUMPTION spaces.

### Governance rules

- Technical names (spaces AND objects) are permanent — decide the convention first.
- Share only finished products between spaces; shared objects are **read-only** in the
  receiving space and the owner can revoke.
- Filter at the source before sharing (org-level filters etc. don't belong in every consumer).
- Cross-space joins are also a **performance** decision (see §8) — prefer building views in
  the space that owns the data and sharing the result.
- **DSP packages are single-space** — a "use case package" spanning spaces is not possible;
  model cross-space dependencies as required packages per space.

---

## 7. Data Integration

### Replication from ECC / S/4

```
Source tables → Replication Flow → Local Table (01_LT_)
```

- Initial load + delta (CDC). Map column types deliberately — SAP `DATS` arrives as VARCHAR
  unless mapped.
- Remote tables (`01_RT_`) are live federation — noticeably slow in analytical queries; use
  local replicas for anything heavy.

### ECC vs S/4HANA source differences

| Topic | ECC | S/4HANA |
|-------|-----|---------|
| FI documents | BKPF + BSEG | ACDOCA (universal journal) |
| Goods movements | MKPF + MSEG | MATDOC |
| CO documents | COBK + COEP | ACDOCA |

### BOM explosion pattern (standard SAP tables)

```sql
SELECT m.MATNR AS PARENT, p.IDNRK AS COMPONENT, p.MENGE, p.MEINS
FROM MAST m
JOIN STKO k ON k.STLNR = m.STLNR AND k.LOEKZ = ''
JOIN STPO p ON p.STLNR = k.STLNR AND p.LOEKZ = ''
WHERE m.LOEKZ = ''
-- filter STLAN (BOM usage) to the relevant usage, e.g. '5' = sales BOM
```

### Flat-to-parent-child hierarchy conversion

Flat level-column hierarchies (child + level-1-parent + level-2-parent + …) convert to
parent-child pairs by UNION ALL across the level columns — one SELECT per level, each
emitting `(child, parent, level)`.

### Currency rates (`TCURR`) — checks before you trust a rate join

Observed on one tenant; verify on yours before relying on any of it.  [field]

- **Test the date handling of the standard currency view with one known rate** before building any
  date join. `TCURR` stores the effective date inverted (`99999999 − GDATU`); whether the view you
  consume already converts it back, and how that appears in its output column, is release- and
  content-dependent — check one rate with a known effective date rather than assuming either way.
- Rates may be maintained only **from the group currency to the foreign currency** — the
  reciprocal then has to be derived. A **negative** `UKURS` means indirect quotation (quantity
  quotation); `FFACT`/`TFACT` apply on top.
- Rate types with a *moving* effective day (average rates dated on varying days) are not
  found by a join on a fixed date. What the report needs is **"last rate ≤ period end"**.
- A rate row with factor 0 exists in real data — see §4.19.

---

## 8. Performance

- HANA's columnar store needs no manual indexes for most workloads; the levers are
  **persistence, scoping, and join locality**.
- Partition big cross joins by a time column where possible; persist the result.
- Avoid: `SELECT *` across spaces · CROSS JOIN without a downstream limiting filter ·
  remote-table access inside heavy analytical queries · multi-level virtual aggregation
  stacks (persist at least one intermediate level).
- DSP has no BW-style packet extraction — an out-of-memory on a huge join is a **design**
  problem (missing persistence/partitioning), not a sizing problem.
- 1 TB+ sources: filter by date range in the Replication Flow itself, not downstream.
- Monitor in the **Data Integration Monitor**.

---

## 9. Security & Authorization

- **Space-level access:** users see only granted spaces; roles per space (Space
  Administrator, Data Engineer, Data Modeler, Data Viewer).
- **Row-level security:** Data Access Controls (DAC) — user-specific row filters defined on
  permission entities, assigned to views/analytic models.
- **Cross-space sharing:** read-only for the receiver, revocable by the owner.
- **Design DAC together with the associations, not after them.** A dimension's DAC can be
  propagated onto a fact through the association (*Apply Dimension Data Access Controls to
  Fact*, §12.3) — which is the clean way to get one row-security definition instead of one per
  consumer. Retrofitting row security onto a model whose facts already carry joined-in
  attributes is markedly harder, so the decision belongs in the modelling phase.
- Row security is only as good as its weakest consumer: a view exposed for consumption without
  a DAC, or an Open SQL Schema database user (`DSP_PROGRAMMATIC_ACCESS.md` §1.4), bypasses it.
  Inventory who can read what through *all* the access planes, not just through the AM.

---

## 10. Deployment Workflow

### New object
1. Create the view in Data Builder, validate (0 errors)
2. Set column semantics (key / measure / dimension)
3. **Deploy** (recent DSP versions save+deploy in one step)
4. Validate with bounded queries — not with an unbounded preview (§5)

### Change to an existing view
1. Edit → Deploy → **verify the deployed timestamp** in the view properties. The deployed
   date is the reliable signal that the change is live; the editor state is not.

### Saved is not deployed
A view can exist, be valid and be visible in the Repository Explorer while never having been
deployed. Anything built on top of it then fails with `The object "<X>" has never been
deployed` — a message that sends people looking for a sharing or spelling problem. This is the
normal outcome of scripted creation paths that save without deploying (the CLI's `--no-deploy`,
or a save step that was never followed by a deploy). Check `#objectStatus` in bulk
(`DSP_PROGRAMMATIC_ACCESS.md` §2.1): `1` = deployed, `2` = redeploy needed, `0` = never
deployed.

### Testing patterns

```sql
-- Unit test: one known key
SELECT * FROM "03_FV_..." WHERE <key> = '...' AND YYYYMM = '202601'

-- Reconciliation: compare totals of two implementations for the same slice
SELECT YYYYMM, SUM(measure) FROM view_a GROUP BY YYYYMM
-- vs. the same aggregate from view_b / the source system

-- Completeness: keys missing on the other side
SELECT DISTINCT f.key FROM fact f
LEFT JOIN dim d ON f.key = d.key
WHERE d.key IS NULL
```

---

## 11. Common Mistakes Checklist

| Mistake | Consequence | Fix |
|---------|-------------|-----|
| No `DATAB DESC` in ROW_NUMBER ordering | stale validity periods win | always add it as final tiebreaker |
| INNER JOIN to a hierarchy/mapping table | unmapped keys silently vanish | LEFT JOIN + COALESCE fallback bucket |
| Missing date/zero filters on condition data | decade-old zero records contaminate averages | `DATAB >= <cutoff>` and `value > 0` |
| Renaming after first deploy | impossible — technical name is locked | plan names upfront |
| Business Builder for new builds | not the strategic path | Analytic Models (§2) |
| Remote tables in heavy queries | timeouts | replicate to Local Tables |
| Fan-out dimensions in joins (e.g. per-channel condition records) | duplicated rows per key | filter or aggregate the fan-out dimension explicitly |
| NULL-key partitions in ROW_NUMBER | NULL groups form their own partition and "win" alongside real keys | handle NULL keys explicitly downstream |
| CTE / `WITH` | parser error | inline subqueries (§4) |
| Unbounded preview on a big fact | frozen session | deploy without preview, validate bounded (§5) |
| Reading a result off the Data Viewer | it shows ~30 rows / ~20 columns and ignores `ORDER BY` | steer with `WHERE`, compare against the reported total (§5) |
| Association target not shared into the consuming space | texts/hierarchies silently don't resolve in the AM | share the whole chain; verify via `inaccessibleDependencies` (§12.0; `DSP_PROGRAMMATIC_ACCESS.md` §2.1) |
| OAuth client created with purpose *API Access* for data/modeling | 403 on everything — the token carries no DW roles | use purpose *Technical User* (headless, scoped roles) or *Interactive Usage* (acts as the human) — `DSP_PROGRAMMATIC_ACCESS.md` §1.1 |
| Trusting HTTP 200 from an API call | many failures answer 200 with an HTML login page or an ignored payload | test the response body, verify with a counted read (`DSP_PROGRAMMATIC_ACCESS.md` §1–2) |
| Lost leading zeros in SAP key fields | joins match nothing; rows disappear through INNER JOINs | `LPAD(TRIM(col), 18, '0')` defensively in the load view (§4.12) |
| Re-persisting right after a deploy | first PERSIST fails, and a follow-up can cancel persistence entirely | wait, retry once, then check the activity list (§5) |
| A hierarchy node with two validity slices | every analytic model on that dimension answers HTTP 500, with no message anywhere | restrict the hierarchy to the current slice; verify per model with the `$metadata` probe (§12.5) |
| `CAST(NULL AS DECIMAL)` in a UNION leg | `Column X could not be resolved` at deploy | `TO_DECIMAL(NULL, p, s)` (§4.15) |
| Computed measure deployed with `scale: 0` | SAC rounds every record before aggregating | never map a NULL scale to 0; check the deployed CSN (§4.18) |
| A rule the business maintains as a hierarchy branch, implemented as an account whitelist in SQL | the two drift apart within days; new accounts pass unfiltered by default | filter on the hierarchy branch plus a short documented exception list (§13) |
| A flag named after its intent but defined by a convenient proxy | seven joins exclude the wrong rows; `SUM(x * NULL)` drops them silently | define the flag on the attribute it is named after; never let a NULL from a conversion reach a SUM (§13) |
| A view with no analytic model above it | it never reaches a user; dead weight in every refactor and test | check from the table: does it reach an AM? name the consumer or drop the view (§13) |
| A KPI defined only in a document | three evaluations, three values, each "correct" | put population, reference and variants on the AM element's `@EndUserText.quickInfo` (§13) |
| Persisted a view, no task chain / schedule / age check | the snapshot ages silently (weeks); every consumer shows old numbers | task chain with `PERSIST` node + schedule + max-age check — or keep it virtual (§5) |
| Task chain with `REMOVE_PERSISTED_DATA` before `PERSIST` | a failed run leaves an empty table | `PERSIST` only; a new snapshot replaces the old (§5) |
| Scheduled chain, consent expired | every node `FAIL_CONSENT_EXPIRED`, nothing else wrong | `datasphere tasks consent get` / `give`; calendar the renewal (§5) |
| Deploy script ignores existing persistence | structure change leaves a view without matching snapshot | default: list persisted views, deploy, check snapshot validity, re-persist where needed; lifting first is a guarded exception (§5) |
| Division guarded by `CASE` only | `304 division by zero` from a row nobody needs | `n / NULLIF(d, 0)` everywhere (§4.19) |
| Ratio measure declared `AVG` over a column that is `NULL` outside the measurement | exactly half (or any wrong factor) of the true value, no error | additive numerator + additive count + `FORMULA` measure (§13) |
| Ratio over amounts in mixed house currencies | SAC empty, InA sums different currencies | convert row-wise to a group currency first (§13) |
| Full-load `UPSERT` into a table with large volume | space memory quota exceeded, space locked (§14.4) | watermark/delta, slices, or "Delete All Before Loading" |
| Transformation flow built through the CLI only | editor shows validation errors, no conversion to SQL possible | build in the UI, then adjust via CLI (§14.4) |
| Spreadsheet-maintained config with `=` notation or empty-vs-NULL selection | cells vanish, restrictions silently disappear | non-`=` prefix, visible spelling of "empty" (§13) |
| "Paid" derived from any clearing date | reversals count as payments | filter by clearing type (§13) |

---

## 12. Semantic Layer — Associations, Texts, Semantic Types & Hierarchies

### 12.0 The cross-space rule (read this first on any multi-space tenant)

**Every entity an association points to must be shared into the space where the consuming
Analytic Model lives.** Associations resolve at *consumption* time, so when an AM in space A
follows a fact's associations to a dimension / text / hierarchy / hierarchy-directory entity
that physically lives in space B, **all of those targets must be shared (Read) into space A** —
the whole chain, not just the first hop.

Symptoms when it's missed: keys displayed instead of descriptions, hierarchies not selectable
in the AM, `entity cannot be found in the repository`, blank texts in the SAC story. Only
deployed objects can be shared; shared objects are read-only for the receiver.

### 12.1 Semantic usage (entity level)

| Semantic usage | Purpose | Notes |
|---|---|---|
| **Relational Dataset** | generic staging / intermediate view | the default for plumbing layers; no analytical semantics |
| **Dimension** | master data: attributes + (compound) key | the thing facts associate to; carries associations to Text and Hierarchy |
| **Text** | language-dependent descriptions for a key | associated *from* a dimension (or, sparingly, from a fact) |
| **Fact** | transactional / measure data | its associations are consumed **only** by the Analytic Model |
| **Hierarchy** | external parent-child hierarchy for one dimension | associated to its dimension |
| **Hierarchy with Directory** | one or more parent-child hierarchies plus a directory of them; nodes may span several dimensions | the BW-style hierarchy — how S/4 and BW hierarchies import |
| ~~Analytical Dataset~~ | **deprecated** | replaced by Fact + Analytic Model |

Field-level **semantic types** are only offered on entities whose usage is Fact, Dimension or
Text. A fact's associations do nothing in plain view consumption — they exist to feed the
Analytic Model.

### 12.2 Semantic types (column level)

Measures: **Amount with Currency** (needs a Currency Code attribute as its unit column) and
**Quantity with Unit** (needs a Unit of Measure attribute). Attributes: Currency Code, Unit of
Measure, Language (ISO-639-1), Text, Image URL, Geolocation, Business/Calendar/System Date.

Mark the columns that identify a record as **key columns** — associations need keys on the
target. Several key columns = a compound key, which brings the representative-key rule below.

### 12.3 Associations vs joins

> A **join** combines data immediately — a one-time operation. An **association** merely
> prepares the conditions for a join that happens later. A join is one-time; an association can
> be used for any number of joins in different contexts.

- Created in the view editor's *Associations* panel or by drawing a line in the E/R model editor.
- From a fact **or** a dimension: map a source attribute to **every** key column of the target.
- Optional *Apply Dimension Data Access Controls to Fact* propagates the dimension's row-level
  DAC to the fact — the clean way to inherit row security.
- **Text association, compound-key rule (verbatim from SAP):** *"When you have defined a
  compound key for a dimension, you must map all key columns to the text entity. You can only
  provide translations for the representative key column. Other key columns cannot be
  translated."*
- **Hard limit in the Analytic Model: only one association per attribute** can be used, even
  when several originate from the same attribute — pick the right one in the attribute's
  Text/Association property.
- Associations deliver **current truth** of master data. For **historic truth** (the attribute
  as it was at posting time) you must **join** the attributes into the fact instead — the
  classic slowly-changing-dimension decision, and it has to be made per attribute, early.

### 12.4 Text entities

Structure (BW/S4-style): key column(s) ✔, `LANGUAGE` ✔ (**ISO-639-1** — S/4 and BW one-character
codes `E`/`D`/`F` are converted implicitly), description column with semantic type Text.

1. Build the text view, usage **Text**, mark key + language, set the semantic types.
2. Add a **Text Association** from the dimension.
3. With a compound key, map all key columns but designate **one representative key** — only that
   one is translatable.
4. Texts-only master data may be associated straight to the fact, but DSP warns against more
   than one text entity per entity; adding a text column on the dimension attribute is cleaner.

### 12.5 Hierarchies — four kinds

| Type | Shape | Defined by |
|---|---|---|
| **Parent-child** | recursive, any depth | a parent column + child column *inside* the dimension |
| **Level-based** | fixed levels | 2+ level columns inside the dimension |
| **External hierarchy** | parent-child in a separate entity | a Hierarchy entity associated to the dimension |
| **Hierarchy with directory** | several parent-child hierarchies + a directory listing them; nodes may span multiple dimensions | own entities, associated; this is what BW/S4 hierarchies import as |

**Hierarchy with directory — what it needs:** a fact, a data-node dimension, text entities per
dimension, optional further node-type dimensions, a **hierarchy directory entity** (usage
Dimension: hierarchy id as key + hierarchy name), and the **hierarchy entity** itself (usage
*Hierarchy with Directory*, keys = child node id + hierarchy id). On the hierarchy entity, set
Parent, Child, the directory association, the node-type column and one entry per node type
(value, whether it is the data node, its id column(s)). Consume it in the AM by enabling the
data-node column as a row and picking the hierarchy under *More → Hierarchy*.

> Note for the consumption side: consuming these **Datasphere-side external hierarchies and
> hierarchies-with-directory** in SAC requires the **Optimized Design Experience**; the Classic
> experience does not support them. (Classic stories handle hierarchies in general perfectly
> well — the restriction is about this hierarchy type, not about drill-down as such.)

A frequent alternative to importing a BW hierarchy directory is to **build the hierarchy in SQL**
off the S/4 set tables (`SETHEADER` / `SETNODE` / `SETLEAF`) and expose the result as a
Hierarchy-with-Directory view. That is often more transparent than the import, and it is the
only option when the hierarchy is maintained as a set rather than as a BW hierarchy.

---

### 12.6 Validity-dated hierarchies: one slice per node, or the analytic model dies

Sources with validity dates give a node that was re-parented **two rows**. The hierarchy view
then carries the key `(NODE, VALID_FROM)`, but the hierarchy *association* on the dimension maps
only `NODE → NODE`. The analytical engine cannot pick a slice and answers **HTTP 500 — no
message, no log entry, and nothing invalid in HANA** (`IS_VALID` stays `TRUE`). SAC shows only
"contact your administrator" plus a correlation id nobody can resolve.

Measured on one tenant: 21 of 31 analytic models failed, and the split was exact — every failing
model carried the affected dimension, none of the working ones did. Of eleven hierarchies,
exactly two had a multiply-sliced node.

**The reproducer to know** — the same path SAC takes, from the logged-in browser session, in
seconds per model, without a story:

```
GET /api/v1/datasphere/consumption/analytical/<SPACE>/<AM>/$metadata
Accept: application/xml            -- with application/json the answer is 406
```

200 = consumable, 500 = broken. Use it to *test* a model change instead of believing it.

**Fix:** restrict the hierarchy to the current slice (`VALID_TO = '99991231'`). The history is not
lost — it stays in the source and belongs in a key-date model, not in the hierarchy. Reporting
shows today's structure.

**The trap next to it, same place:** orphan handling ("empty parent → collector node") turns the
**root** into a child of the collector when the root itself has an empty parent — a cycle, a
hierarchy without a root. HANA does not notice that either. On the tenant above it was a genuine
second defect, but **not** the cause of the 500s: perfect correlation, wrongly guessed causality.
The counter-check that rules out the wrong explanation: another validity-dated hierarchy *without*
a multiply-sliced node was never affected. Only the intervention decides.

---

## 13. Design Rules from the Field

Seven rules that each cost a day or a demo. None depends on a specific tenant.

### No consumer, no view

**Only analytic models are usable from SAC.** A view without a cube above it has no path to a
user — justifications like "belongs on a tile wall" are not reasons but impossibilities, because
without an AM the wall cannot exist. **Check from the table, not from the view:** for every
table, does it get passed through to an analytic model? If not, there are exactly two honest
answers: it feeds something (customizing that drives an account determination; a text on a
dimension) — then justify it **with the consumer's name**, never with a layer rule; or it answers
nothing — then the table is the problem, not the view. "1:1 inbound layer by convention" is
**not** a justification: an inbound layer is a connection point, and a connection with nothing
connected is ballast carried and tested through every refactor. After turning the check around on
one model, 57 of 79 tables reached a cube, none remained open — and a finished supplier-on-time
view turned out to have been built and never wired up.

### A KPI without a definition drifts

Twice in one day: the same KPI, three evaluations, three values — **each computed correctly,
each defined differently** (scrap *rate* vs scrap *in euros*; pooled across all machines vs per
machine, where pooling bakes the between-machine level difference into the lag; a different data
snapshot). **The definition belongs on the object** — `@EndUserText.quickInfo` on the element in
the analytic model, where a modeller opens it — not in a document next to it: population,
reference figure / reference date, assignment rule, and **the variants with their values**,
phrased as "whoever names a different number names a different population."

A side finding of the same kind: on-time delivery measured against the *re-maintained* date came
out at exactly **100.00 %** — a KPI that measures one's own date maintenance and carries no
information. Against the frozen original date: 91 %. The 100 % is the result, not the 91.

### A flag named after its intent, defined by the convenient proxy

A flag meant to mark fixed-rate exchange rows was defined as "rate date ends in 0101" — that is
the **January row**, not the fixed rate; both rate types have a January row. Seven currency joins
therefore excluded the January *monthly* rate as well, the conversion returned `NULL`,
`SUM(amount * NULL)` dropped the row silently, and revenue in the warehouse sat **3.5 % below**
the same stock in a second system — a gap that would have appeared side by side in a demo. A
quality view that did not filter on rate type at all hit **two** rate rows per posting and
reported 4.9 million "checked" rows for 3.2 million real ones.

The rule: the condition of a flag belongs on the attribute it is named after (`RATE_TYPE = '1JAN'`),
not on a date that usually coincides with it. And **a NULL from a conversion must never reach a
SUM** — the row vanishes there instead of standing out. The silent one (missing rate → factor 1
instead of aborting) is the same mistake with the opposite sign.

### A filter whitelist drifts from the hierarchy it mirrors

A business rule ("material cost only from production orders") implemented as an **account
whitelist in the view SQL**, while the business maintains the account hierarchy in the member
dimension: within six days, 6 of 16 accounts in the relevant branch were missing from the list
and passed unfiltered, and one list entry was no longer a member at all. **Flip the default:**
express the rule on the hierarchy branch (`PARENT_KEY LIKE '<branch>%'`) plus a short,
documented exception list. Then new members are right by default and an exception requires a
decision. This holds for any rule whose scope is maintained somewhere else.

### An analytic model has no jump target

There is no equivalent of BW's report-report interface (RSBBS/RRI). SAP's RRI in SAC is attached
to **BEx queries over BW live connections**, not to Datasphere models. A jump is a property of
the SAC **story** (Linked Analysis), and its prerequisite sits in the Datasphere model: the
widgets must be based on the same model, or the source models must contain linked dimensions
whose **IDs match**. Two fact columns with the same name are not enough — the conformed
dimension with an identical id is the real work, and it belongs in the model, not in the story.

Two things to plan for:

- **The SAC-side technical name of a Datasphere dimension is not deploy-stable** (SAP KBA
  3487607): charts break after a redeploy of the cube without anything being wrong with the
  model. Read the value in SAC after every model deploy — and never `delete` + `create` a model
  (`DSP_PROGRAMMATIC_ACCESS.md` §1.2).
- **Grain.** Jumping from a summary tile is the mistake. Measured on a document-flow model
  (1.8 million edges, 134 thousand chains, median 10 edges per chain): a sales tile at customer ×
  month hit ~10 chains on average, a finance tile at account × period hit **826** (max 8,510).
  The jump belongs on a row already broken down to the chain — two-stage: tile → document list →
  document flow. Cubes whose grain sits above the document structurally cannot jump; that is not
  an omission, it is something to state.

### Consistency is not realism

A synthetic company dataset passed **all** 150-odd checks (consistency before load,
reconciliation after) and was still unbelievable as enterprise data, because **every check was
internal** — document against posting, total against total, grain against grain. Nothing compared
against an external anchor. What slipped through with green checks: revenue per employee of
€1.3 M against an industry band of 0.2–0.35; a personnel-cost ratio of 4.6 % instead of 22–32 %;
**currency-blind standard prices** (the same material at 76 EUR, 77 CHF, 75 MXN — every
document balances, so nothing turns red, but one company booked €164 M of price variance on
€6.9 M of revenue); 41 % of foreign-currency lines never converted. **Every synthetic or migrated
dataset needs a second kind of check: industry KPI bands** — revenue per head, material ratio,
personnel-cost ratio, inventory turns, asset intensity, payment terms. They find in minutes what
consistency checks never will. The revealing sentence comes *before* the first drill-down:
"You make €1.2 billion with 900 people — what exactly do you manufacture?" Whoever builds demo or
test data should be able to say that sentence before an audience does.

### A ratio is two additive measures, never an average of a distance

A duration measure (days between two dates) lives on a fact whose rows are of two kinds, and the
column is `NULL` on one kind. Declared as an `AVG` measure, the model returned **exactly half** the true value: the aggregation
divided the sum by the count of **all** rows, not of the measured ones. No error, every SQL check on the underlying rows was correct.  [field]

Fix, and a rule: expose an **additive numerator** (sum of days, `0` outside the measurement)
and an **additive count** (1 on measured rows only), and define the ratio as a calculated
measure with `@Aggregation.default: FORMULA` — evaluated *after* aggregation, so it is right at
every level. Keep the old measure name, so stories bound to it keep working. Put the numerator
and denominator definition into the measure's `quickInfo` (§13, "A KPI without a definition
drifts").

### A ratio across house currencies has no value

Numerator and denominator that sit in the **local currency of the company code** (several
different currencies in one result) produce a ratio that SAC leaves **empty** (it refuses to add different currencies) while the InA query happily sums different currencies. Both look like a modelling problem; it is a unit
problem.  [field]

Convert **row by row, before aggregation**: add group-currency operand columns (amount × monthly rate of the
posting period of that row), declare them with the group-currency column as their currency, and
build the ratio over those. If a rate is missing, the converted value is `NULL` in numerator and
denominator alike, so the ratio stays consistent — but state that the periods without a rate
are missing from the ratio.

### A clearing date is not a payment

A status derived from any clearing date counts a document cleared by a
**reversal** as completed, and the derived lead time shrinks with every cancelled document. The clearing *type* has to be part of the definition — only the clearing that
is a payment may set the "paid" stage and the payment date. Check the distinct values of the
clearing-type field before you name anything "paid".  [field]

### A configuration that lives in a spreadsheet has three silent failures

When business users maintain report definitions in a spreadsheet that is exported to CSV and
loaded into local tables:

1. **In a spreadsheet, every cell starting with `=` is a formula.** A cell notation such as
   `=KPI[YTD]` is turned into a (broken) formula on save and comes back empty when read with
   cached values — silently. Use a different prefix for your own notation.
2. **CSV has no difference between `''` and `NULL`.** A selection "partner = empty" (external
   business) becomes "no restriction" after the round trip. Give "empty" a visible spelling
   (e.g. two apostrophes) and translate it back in the loader.
3. **Field lengths are checked at load, late.** Datasphere rejects the **whole** change set when
   one value is too long. That is the good variant (nothing half-written), but the message
   arrives after the upload, so validate lengths in the spreadsheet tool first.

### Percentage variance divides by the absolute base

`(A − B) / |B| × 100` — the BEx `%A` convention. With a negative base (a budgeted loss) the
plain `(A − B) / B` flips the sign of the variance, so an improvement is shown as a
deterioration. And to be aggregation-safe the divisor is `ABS(Σ base)`, **not** `Σ ABS(base)`: a
report engine that carries numerator and denominator as separate additive measures and applies
`NUM / ABS(DEN)` at display time gets this right on every level.  [field]

### Read the whole panel before saying "the product can't"

Two SAC table features were communicated to a client as hard limits, and an architecture
recommendation (deviations as separate measures) was derived from them — both were wrong.
Thresholds *can* be limited to individual column members (the filter block of the threshold
dialog is a multi-select over the members of each axis; in a story written through the API the
widget must also apply it, i.e. its threshold binding's `selectedDimensions` has to equal the
filter dimensions, `../agent-operated-sap/SAC_THRESHOLDS_TRAFFIC_LIGHTS.md` §2), and number scaling *does* exist — several
screen heights below the fold of the Format panel, scoped to a region rather than a row. And a
validation-rule option that two review rounds had removed as "invented" turned out to exist
verbatim in the help. The rule for a knowledge base: adding a precise claim (an option name, a
menu path, an enum) needs evidence — and **removing one needs the same evidence**. A "not found"
from a search endpoint or a plain fetch of a single-page-app documentation site is not a refutation.

---

## 14. Persisting with Transformation Flows: Delta, Watermark and the Memory Budget

Evidence base: a live probe on a sandbox tenant (CLI `2026.22.x`) plus SAP Help. Where the probe and
the documentation differ, the probe wins and is marked. **Only record counts, run logs and
generated SQL were verified — not target *values*.** The delete path through a delta chain was
**not** tested.

### 14.0 Seven design principles

1. **Virtual first.** Views are the semantic, join and reporting layer. "Persist everything" does
   not scale (memory quota; manual partition work).
2. **Persist = transformation flow into a local table, not a persisted view.** A local table sits
   on **disk** by default, a persisted view sits in **memory**. A view persisted by task is always
   a full snapshot.
3. **Delta where the volume is.** Inbound: replication flow → local table **with Delta Capture** →
   graphical delta transformation flow → Delta-Capture target. Decide Delta Capture **when you
   create the table** — in our probe the switch was disabled on a deployed table (SAP KBA 3630734 describes an exception for exported tables — verify, unverified here).
4. **No system delta → build a watermark** (§14.3). The target table is the pointer.
5. **Never full-load `UPSERT` on large volume.** The key comparison happens in memory and can
   lock the space (§14.4).
6. **A persisted view with partitions is the exception** (one or two demonstrably expensive
   views): partitions are manual, there is no real delta, and partition settings are reported
   not to be transported.
7. **Build transformation flows in the UI, adjust them through the CLI.** CLI-created flows have
   no `uiModel` (§14.4).

Companion rule for what you choose to keep **in memory**: raw/harmonised layers virtual or on-disk
local tables; in-memory only for marts, consumption and hot dimensions; persisted views sparingly.
Memory, not disk, is what a project runs out of.

### 14.1 Verified facts

| Fact | Evidence |
|---|---|
| Graphical views, SQL views, SQLScript table functions and views with input parameters work as the **source** of a transformation flow | [probe] |
| A view as source supports **Initial Only** (full load). "Loading delta changes from views is not supported" | [documented] |
| Excluded as a source: views that reference remote tables (also indirectly) or carry a data access control, or consume a view that does (exception: BW-bridge remote tables). The run aborts with an error | [documented] |
| A plain view as source with "Initial and Delta" fails validation: *"…not supported if the source is not delta-enabled"* (the run is never started) | [probe] |
| A transformation flow **always writes `UPSERT` over the key**. There is no append mode. The only alternative is "Delete All Before Loading" = truncate + insert | [probe] [documented] |
| Delta Capture can only be set on **new** tables; the switch is disabled on a deployed table; a key column is mandatory | [probe] [documented] |
| A Delta-Capture table is **two objects**: `<T>` (active-records view without delete/before-image rows) and `<T>_Delta` (carries `Change_Type`, `Change_Date`) | [probe] |
| **True delta** (Initial and Delta) ran only with the *graphical* view transformation on a Delta-Capture table into a Delta-Capture target. Run 2 without change: 0 records; run 3: only the 2 changed rows | [probe] |
| A *SQL* view transformation on a Delta-Capture source does not make the source delta-capable (the delta switch stays off). SQLScript was not tested | [probe] |
| The delta filter is `Change_Date >= watermark` — **inclusive**; the last batch can be read twice | [probe] |
| A flow that writes into `<T>_Delta` sets `Change_Type = 'L'` and a current timestamp: insert and update become indistinguishable | [probe] |
| Writing into the Delta-Capture *main* table as a target fails with a rollback; the target must be `<T>_Delta` | [probe] |
| A flow cannot produce deletes. Delta-chain propagation of `Change_Type = 'D'` (e.g. from a replication flow) is documented but **not tested** | [probe] [documented] |
| Watermark semantics: timestamp ≥ watermark; after success = start time of the run; reset in the Data Integration Monitor (Delta Capture settings) | [documented] |
| **Self-reference works:** a SQLScript source may read the flow's own target (`MAX(CHANGED_AT)`), deploy and run are fine | [probe] |
| Per flow only **one** Delta-Capture source; no union with a Delta-Capture source; no aggregation with a Delta-Capture target; deletes can get lost in inner joins on active-records views | [documented] |
| `<T>_Delta` is an internal object; its structure may change incompatibly — do not hand it to external consumers | [documented] |
| A run fails after more than 48 h | [documented] |
| Persisted views live in memory; local tables default to disk, optionally in-memory; the storage selector offers only disk / in-memory in a space without data lake | [documented] [probe] |
| Partition ranges on one dimension column; locked partitions are skipped on refresh; changing the partition definition forces a full load | [documented] |
| Partition settings are not transported (reported in an SAP KBA that was not read in full — **verify**) | [documented, unverified] |
| A source schema change on a replicated source table breaks delta replication flows and re-creation forces an initial load (reported in an SAP KBA that was not read in full — **verify**) | [documented, unverified] |

### 14.2 Decision table

| Building block | Use when | Not when |
|---|---|---|
| Virtual view | reporting/semantic layer, joins, filters, currency, light logic, volume computable on the fly | heavy multi-stage aggregation over large data; slow remote sources |
| Persisted view | expensive, frequently read propagation/mart view; full run takes minutes; no delta needed | growing large data (each run is a full snapshot); history needed. Costs **memory** |
| Persisted view + partitions | large view where only a recent slice changes and old partitions can be locked | a permanent substitute for delta: ranges and locks are manual, structure change drops persistence |
| Transformation flow, full → local table | SQLScript logic; an intermediate layer for many consumers; **source is a view** (then only full is possible); table on disk spares the memory quota | tiny, fast data (a view is enough); **large volume via `UPSERT`** — see §14.4 |
| Delta transformation flow (Delta-Capture table → graphical transformation → Delta-Capture target) | large, growing data; source is a local Delta-Capture table (e.g. from a replication flow); deletes should propagate | source is a view or remote table; several delta sources; logic that needs SQL/SQLScript |
| Home-made delta (watermark + `UPSERT`) | source has a reliable change timestamp but no Delta Capture | no change marker → hash diff; deletes matter → reconcile |

Use a **task chain** rather than individual schedules.

### 14.3 Delta patterns

**1. Native delta chain** — source → local table with Delta Capture → transformation flow
(Initial and Delta) → target with Delta Capture.

- Graphical view transformation only (§14.1).
- In the source node choose *"Load from Table: Delta Capture"*, **not** "All Active Records".
  The delta switches of the flow **and** the target must be on; both tables need a key.
- The watermark is inclusive (`>=`), so the last batch may arrive twice. The target is `UPSERT`,
  so this is harmless — unless a consumer *counts* or *appends*.
- If you need real I/U/D change types, fill the source via a replication flow; a flow that writes
  `<T>_Delta` produces only `L`.
- A watermark reset in the monitor reloads the target completely; needed when the target changes.

**2. Home-made watermark delta** — the source may be a view or a plain table. Verified as a
SQLScript view transformation (component `com.sap.dwc.sqlscripttransform`), target with primary
key, load type *Initial Only*:

```sql
return select "ID", "AMOUNT", "CHANGED_AT"
  from "<SOURCE>"
  where "CHANGED_AT" > (select coalesce(max("CHANGED_AT"), to_timestamp('1900-01-01 00:00:00'))
                        from "<TARGET>");
```

Result: run 1 = 3 rows, a run without changes = 0, afterwards only the 2 changed/new rows.

**There is no stored pointer: the target is the pointer.** The sub-select reads the maximum
change timestamp from the flow's own target (empty target → `coalesce` to 1900 = initial load),
the source delivers only newer rows, `UPSERT` writes by key, and the new maximum now sits in the
target. Conditions: `CHANGED_AT` is set on **every** change and is monotonic; **only this flow
writes** the target (otherwise the watermark jumps); a reload means **truncating the target**.

The tested form used `>` without overlap. The recommended production form is `>=` plus an
overlap window — this is **[inferred]**, not tested in production:

```sql
where "CHANGED_AT" >= add_days((select coalesce(max("CHANGED_AT"), to_timestamp('1900-01-01'))
                                from "<TARGET>"), -N)
```

`N` = longest expected lateness (days; `add_seconds` for hours). `UPSERT` by key makes the overlap
idempotent. By construction, `>` can lose rows with an identical timestamp and rows committed late [inferred]. Use the **source's
change marker, never the load time**.

**3. Deletes.** Neither a watermark nor a transformation flow sees a hard delete in the source,
and a flow cannot generate one.  [inferred, untested]

- Tombstone: a second flow reads target keys that are missing from the source (`NOT EXISTS`) and
  sets `DELETED = 'X'` by `UPSERT`; the consumer view filters the flag.
- Periodic full reconciliation, e.g. weekly "Delete All Before Loading" (truncate + insert) as a
  full run, or a key-only comparison.
- A delete feed from the source, if there is one.
- Watch out: deletes can be lost in inner joins on active-records views.

**4. Hash diff** (no change marker). The target keeps a `ROW_HASH`; the flow selects new or changed
rows:

```sql
-- project the hash so it is written into the target as ROW_HASH
-- (HASH_SHA256 takes VARBINARY, hence to_binary around the serialized string)
select x.* from (
  select s.*,
         hash_sha256(to_binary(
           case when s.<A> is null then '~N;' else '~V' || length(to_nvarchar(s.<A>)) || ':' || to_nvarchar(s.<A>) || ';' end ||
           case when s.<B> is null then '~N;' else '~V' || length(to_nvarchar(s.<B>)) || ':' || to_nvarchar(s.<B>) || ';' end)) as ROW_HASH
  from <S> s ) x
left join <T> t on t.<KEY> = x.<KEY>
where t.<KEY> is null
   or t.ROW_HASH is null            -- missing hash (legacy rows): treat as changed
   or t.ROW_HASH <> x.ROW_HASH
```

The hash must be **in the output**: map `ROW_HASH` to the target column, otherwise
the next run compares against nothing. A `NULL` target hash makes `<>` evaluate to unknown and
silently skips the row, hence the explicit `IS NULL` branch.

Full source scan per run, small write volume. Serialise **typed, length-prefixed, with an explicit
NULL marker**: a plain `coalesce(x,'') || '|' || …` makes `NULL` equal to `''` and lets an
embedded delimiter shift values between columns. Use a fixed format for numbers and dates (not
locale-dependent) and the same expression on both sides. [inferred, untested]

**5. Adapter idea.** Run your own logic once through pattern 2 or 4 into a *new* Delta-Capture
table and use the native delta downstream. A flow writing into `_Delta` yields `Change_Type = 'L'`.
[inferred, untested]

### 14.4 Gotchas

- **Full-load `UPSERT` can lock the space.** A flow with full load and `UPSERT` built (in hidden
  schemas, visible only in the monitor) a large temporary comparison table in memory; run time
  well over an hour, space over its memory quota → space locked.  [field]
  Mechanism **[inferred]**: `UPSERT <target> SELECT … FROM <flow>$TRF_TV_…` materialises the whole
  source result and matches it against the target by key — on a full load, the entire volume
  every time. Countermeasures:
  1. Full load into a non-Delta-Capture target with *"Delete All Before Loading"* (truncate +
     insert, no key matching). Whether Datasphere then really issues `INSERT` instead of `UPSERT`
     is to be confirmed in the run-log SQL [untested].
  2. Keep the per-run volume small: watermark/delta instead of full `UPSERT`, or load in slices
     (several flows, or a filter per year/range) inside one task chain.
  3. Space workload management: set a **statement memory limit**, so an out-of-control run dies
     with OOM instead of pushing the space over quota [SAP feature; effect on flow runs untested].
  4. Never run a large full flow untested in a productive space; measure the peak small first.
- **CLI-created flows have no `uiModel`:** the graphical editor shows validation errors and the
  flow cannot be converted to SQL ("not possible to convert Graphical View Transform with
  errors"); deploy and run still work. For delta flows build in the UI and adjust via CLI.
- **A failed CLI deploy still persists the object** ("Changes to Deploy"); creating it again
  answers `ObjectAlreadyExists` — then `update`.
- **Delta Capture is normally not switchable on a deployed table.** Check the documented
  exception first (§5, item 3; SAP KBA 3630734, unverified here). If it does not apply, treat
  "re-create the table" as an approved migration, not a casual fix: back up the data, check
  dependent objects (flows, views, consumers), copy-test into the new table, and verify the
  restore path before switching consumers. Through the CLI a
  Delta-Capture table is only created with an *exactly* correct CSN (guessing it ends in
  `INVALID_DELTA`); take the CSN from a table made in the UI.
- A hand-built SQLScript transformation needs the component `com.sap.dwc.sqlscripttransform`,
  not `viewtransform`.
- The CLI has **no command to run a transformation flow** — start it in the UI, read logs with
  `tasks logs get-extended`.
- Drag & drop in the Data Builder under browser automation works only with real drag events
  (`Input.setInterceptDrags`), cf. `DSP_PROGRAMMATIC_ACCESS.md` §5.
- A view with input parameters: CLI create hung for about two minutes, then succeeded. Passing a
  parameter through from the flow is untested.

### 14.5 Still untested (do not build on it)

Deletes through the delta chain (`Change_Type = 'D'` from a replication flow, the data editor,
file upload, "Delete All Before Loading"); a delta flow with a SQLScript transformation on a
Delta-Capture source; actually *running* a plain-view source with "Initial and Delta"; parameter
pass-through into parameterised views; partition options of persisted views and their transport;
hash-diff, tombstone and adapter patterns; target *values* via data preview; the exact release
number; capacity-unit cost of the Spark/file-space options.
