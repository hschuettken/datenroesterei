# Spec-driven generation of Datasphere views, semantics and analytic models

*Part of [agent-operated-sap](README.md). [field] — a large view chain with analytic models built this way. The tooling is not published; the mechanism is.*

**Thesis.** At more than a few dozen objects, hand-typed Datasphere models have a second source of
truth the moment they exist — the model *and* whatever documents it. If one specification
produces the SQL, the semantics, the analytic model and the documentation, there is nothing left
to drift, a trap fixed once is fixed everywhere, and an agent can regenerate and redeploy with
confidence instead of hand-editing 200 objects.

---

## 1. The chain

```
specification                     (data dictionary: tables, fields, kind, semantic role; config tables)
   │
   ├── view SQL            one .sql per view
   ├── semantics sidecar   one .semantics.json per view
   ├── analytic models     CSN (definitions + businessLayerDefinitions), derived from the sidecars
   ├── deploy order        a generated file that states the order and why
   └── documentation       measure notes, sign hints — same sentence everywhere
   │
   ▼
lint (trap checker) ──► deploy (ordered, persistence-aware) ──► read-back ──► verify
```

**Generated artefacts are products, not documents.** Do not edit them; change the spec or the
generator. A header saying so in each file is cheap and prevents the fix that gets overwritten on
the next run.

## 2. The semantics sidecar

The SQL carries the logic; everything the SQL cannot say goes into a small JSON next to it. The
fields it needs to carry are exactly the ones the SQL editor's inspector would ask a human for:

```json
{
  "pattern": "ANALYTICAL_FACT",
  "keys": ["<KEY1>", "<KEY2>"],
  "measures": {"<M1>": {"aggregation": "SUM", "currency": "<CURRENCY_COL>"},
               "<M2>": {"aggregation": "SUM", "unit": "<UNIT_COL>"}},
  "currencyCodes": ["<CURRENCY_COL>"], "unitCodes": ["<UNIT_COL>"],
  "text": {…}, "associations": [{…}], "hierarchies": [{…}],
  "representativeKey": "<ATTR>"
}
```

The deploy tool applies it on top of the compiled CSN. Pattern by kind of table — one lookup,
not a decision per object:

| kind of source table | pattern |
|---|---|
| master data, customizing | `ANALYTICAL_DIMENSION` |
| finance, documents, states, high-volume measurement data | `ANALYTICAL_FACT` |
| a document-flow edge list | `DATA_STRUCTURE` (it is a graph, not a fact) |

Unknown kind → **stop with an error naming the missing mapping**, not a default.

Include in the SQL generation, as columns *next to* the derived ones: the **raw** amount (`*_SAP`)
beside the sign-converted reporting amount, so a reconciliation view can check against the
posting rather than against your reading of it.

## 3. A naming rule that keeps the tooling dumb

The same SQL text goes to two places in different forms: to Datasphere's compiler **unchanged**
(objects of the space are addressed unqualified; a schema prefix breaks the SQL→CQN step) and to
HANA for the column description **qualified** (source tables into the Open SQL Schema, already
deployed views into the space schema). The one rule that makes this work:

> **Every object name stands bare and in double quotes, with no schema.** Qualifying is the
> tool's job.

For the tool to tell tables from views by name alone, use a view-prefix pattern that ends in an
underscore and that no source table can match — `PFX_T_COMPANY` (a view) against `PFX_T001W` (a table),
`PFX_F_JOURNAL` (a view) against `PFX_FSITEM` (a table). One regular expression, listed in the
generated deploy-order file, together with the instruction to extend the tool before the first
deploy of a new prefix.

## 4. Layers and order

`inbound` (1:1 projection) → `text` → `hierarchy` → `dimension` → `harmonised` (sign, calendar,
currency, version roles) → `fact` → `logic` (derived views) → `quality` (reconciliation).
Deploy **in that order, bottom-up**. A fact deployed before its dimension answers
`MISSING_DEPENDENCY`, which looks exactly like a modelling error. Writing the order into a
generated file, with the reason per layer, removes the argument.

*Inbound is a layer without logic, but not without selection.* Pull a source table only if it
appears in a dimension, a fact, a derivation or a reconciliation; give the reason per table in
the generated order file. A table with no consumer costs deploy time and is carried through every
refactor (`../datasphere-sac-field-guide/DSP_KNOWLEDGE.md` §13, "No consumer, no view").

**One source for every constant.** The cut-off between actuals and forecast comes from the
generator's calendar and is written into the SQL as a literal — a view cannot read the
generator's calendar, and a second hand-maintained cut-off date is exactly where model and data
drift apart. Roots of hierarchies are read from customizing in a sub-select, not written as
strings. Both are the same rule: no number or name appears twice.

## 5. The trap linter

Every trap that was ever hit becomes a check on **every generated file, before it is written**. A
trap in the product is a bug of the generator, not of the deploy. The set used, each of which
was hit at least once (details in `../datasphere-sac-field-guide/DSP_KNOWLEDGE.md` §4):

| # | Check | Symptom it prevents |
|---|---|---|
| 1 | no leading `--` comment before the first `SELECT` | `400 CDS compilation failed`, quoting the whole statement, naming no cause |
| 2 | no `--` comment *behind* code on a line | same (tools usually strip only whole-line comments) |
| 3 | no `WITH` / CTE | `Mismatched input '<' expecting 'select'` |
| 4 | no `CAST(NULL AS DECIMAL/NUMERIC)` | `CSN_COMPILATION_FAIL … could not be resolved` → `TO_DECIMAL(NULL,p,s)` |
| 5 | no constant join condition (`ON 1 = 1`) | rejected at deploy |
| 6 | every `DECIMAL(p,s)` has 2 arguments, every `TO_DECIMAL(v,p,s)` has 3 | scale-less decimal → `scale: 0` → SAC rounds each record |
| 7 | no `;` inside the statement | a second statement |
| 8 | balanced parentheses and quotes | otherwise first noticed by HANA |

Implementation note: the DECIMAL check must parse parentheses to depth — arguments contain
brackets (`TO_DECIMAL(SUM(f."X"), 23, 2)`), a naive regular expression gives false positives or
none. Strip string literals before counting anything.

## 6. Analytic models from the sidecars

Models come from the **same sidecars** — a hand-maintained model would be the second truth the
approach exists to avoid.

- Elements carry **no `type`** (only `@EndUserText.label`, plus `@AnalyticsDetails.measureType`
  on measures); association elements are the single exception. A `type` makes `create` fail with
  a misleading `409 ObjectAlreadyExists`.
- Existing model → `update --technical-name`, never delete + create (new object id, bound stories
  lose their binding silently).
- The generator **checks that the fact underneath is an `ANALYTICAL_FACT`** (and carries the
  `DATA_STRUCTURE` capability, `../datasphere-sac-field-guide/DSP_PROGRAMMATIC_ACCESS.md` §1.2) before building anything.
- A cube that only projects fact columns gives SAC technical keys ("1000", "PC-4711"). Texts and
  hierarchies hang on the dimension views, and the model reaches them only if it declares them
  as `dimensionSources`: the cube declares **its own association** to the dimension view (as a
  `mixin` over `$projection`), and the `associationContexts` say through which step of the fact
  it is reachable. Copy the exact shape from an existing model of the tenant; take the
  `businessLayerDefinitions` version string from there too — a different value would be a guess.
- A **ratio is a `FORMULA` measure over two additive measures** (evaluated *after* aggregation),
  never an `AVG` over a row-level column (`../datasphere-sac-field-guide/DSP_KNOWLEDGE.md` §13). Its `quickInfo` carries the
  definition: numerator, denominator, population, variants.
- **Deploy the models in the same run as the views.** A generator whose "all" iterates `*.sql`
  never touches the `.json` consumption layer, and says nothing about it.
- Deploy order inside the models: models first, then the view they use, when a view changes
  (`NOT_MODIFY_IN_USE`).

## 7. Persistence inside the pipeline

Regenerating is also a persistence event. The deploy step should:

1. list which of this run's views are persisted;
2. **default: do not lift persistence.** Deploy, then check whether the snapshot is still valid
   (`../datasphere-sac-field-guide/DSP_KNOWLEDGE.md` §5). Lift persistence beforehand only for bulk
   runs where structural changes cannot be told apart, and only in a maintenance window with a
   tested restore path;
3. deploy;
4. persist again where needed and **retry once on the typical first failure** (the first `PERSIST`
   right after a deploy tends to fail); check that the follow-up activity is not
   `CANCEL_PERSISTENCY`;
5. verify the snapshot age and row count afterwards (same section). A lifted view is virtual
   in between, so downstream readers see live-computation cost, not an empty table.

Do not use `REMOVE_PERSISTED_DATA` in front of a `PERSIST`; see the same section.

Also: a persisted view needs a task chain with a schedule (§5 there), or it should be left virtual.

## 8. Verification that is not circular

A generated model that is checked only by the generator's own test proves little. What worked:

- **Parity against the previous implementation, cell by cell,** on the displayed value over
  several periods — zero deviations. The cells that *did* differ were then examined one by one and
  turned out to be bugs of the old version (typically conversion and base-handling errors).
  Each became its own test.
- **A second implementation of the figure**, written independently from the raw fact (direct SQL
  on the source view), compared to the pipeline's output to the cent.
- **Reconciliation views** in the model itself (quality layer) — see
  `DSP_AGENT_OPERATIONS_MONITORING.md` §5.
- **Run the same tests against the deployed views**, not only against the staging copy: the
  verification suite is parameterised by the schema it reads.
- **Read back the deployed CSN** (`scale`, `query`, associations, capability annotations), see
  `DSP_AGENT_OPERATING_PLAYBOOK.md` §4.

---

## 9. Configuration instead of regeneration

The spec-driven idea scales one level up: instead of generating a view per report, generate a
**fixed chain of views once** and keep the report content in **configuration tables**. A further
report is then table maintenance, not new SQL. A first version that is wired to exactly one report
layout cannot be extended without new SQL.

**Two kinds of change, two mechanisms.**
- **Structure** (which fact, which grain, which characteristics can be selected) changes rarely
  and means *"regenerate"*: a specification file produces DDL and views.
- **Content** (measures, formulas, columns, reports) changes constantly and is *table
  maintenance*.

Generic design alternatives, in the order they tend to matter:

- Keep a **measure catalogue** separate from the **report layout**; helper measures are simply
  catalogue entries no report shows.
- Make the **time dimension (period, cumulative, prior-year offset) a property of the layout**,
  not of the catalogue, and compute only the combinations a report actually needs.
- Treat **currency or unit variants as a dimension**, not as duplicated columns or views.
- Express formulas as weighted sums of catalogue entries over weighted sums (linear-fractional), and evaluate
  them *after* aggregation in the analytic model. Everything else (products, MIN/MAX, IF) is a new
  rule type in the generator, not an interpreter in SQL.
- Use **rules with placeholders and a most-specific-wins order** instead of writing out blank cells one by one.
- Fix the **contract to the analytic model** (additive numerator and denominator measures, ratio
  after aggregation) so one model serves any number of reports; a new report adds only its own key.

**Honest limits.**
- A formula on a *ratio row* is right at leaf grain but not aggregation-safe; as a **column**
  formula over the ratio it is.
- Every formula stage re-reads the chain below it; on large volumes **persist the intermediate
  layer** to break the repeated evaluation (subject to the persistence rules in §7).
- Computing only the demanded combinations keeps a single report x period cheap even over many
  organisational units.

**Maintaining the configuration in a spreadsheet** has three silent failures: `=` notation
becomes a formula, `''` becomes `NULL` in CSV, over-long values reject the whole change set at
load. The variance convention (`%A` divides by the absolute base) matters too. See
`../datasphere-sac-field-guide/DSP_KNOWLEDGE.md` §13.


---

## 10. Pitfalls specific to generating (collected)

- **Re-deploying a fact from SQL overwrites associations drawn in the UI.** If associations on
  SQL views can only be drawn in the UI (differently spelled keys), the UI-drawn object is the
  master; change it by fetch → merge → deploy. `../datasphere-sac-field-guide/DSP_PROGRAMMATIC_ACCESS.md` §1.2.
- **A fact changed while a model reads it** is refused; reduce the model, change the fact,
  restore the model (do not delete it).
- **A comment you did not write breaks the compile.** `--` comments in generated SQL: do not
  generate them (or strip them in the deploy step *and* lint for them).
- **The echoed statement eats your message budget.** The compile error repeats the whole SQL; drop
  the echoed field before truncating the response or you never see the actual complaint.
- **Generated does not mean deployed.** Keep a status command that compares generated names with
  the repository's `#objectStatus` (1 deployed, 2 redeploy needed, 0 never deployed).
