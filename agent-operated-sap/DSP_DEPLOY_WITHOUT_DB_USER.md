# Deploying into a Datasphere tenant where you have no database user

*Part of [agent-operated-sap](README.md). [field] — worked end to end for local tables and views on a
tenant without a database user; the mechanism is general.*

## The problem

The deploy route (`POST /dwaas-core/deploy/<SPACE>/base`) needs, with every view, the **column list**
(`elements`). The SQL editor computes it in the client; the usual script-side trick is to let HANA
describe the query — which needs an **Open SQL Schema database user in the target space**
(`../datasphere-sac-field-guide/DSP_PROGRAMMATIC_ACCESS.md` §1.2, "Do not derive `elements` yourself"). On a tenant that belongs to someone
else you often do not get one. Without it HANA cannot describe anything there, and hand-deriving
`elements` brings back the scale trap (`../datasphere-sac-field-guide/DSP_KNOWLEDGE.md` §4.18).

## The mechanism: describe in your own HANA, deploy in theirs

1. For **every source object the view reads in the target tenant**, create an **empty stand-in
   with the identical name and identical column types** in a HANA schema you own (types taken from
   the CSN of the target object, read-only).
2. After each of **your own** views deploys in the target tenant, re-create it in your HANA as a
   HANA view of the same name.
3. To deploy a view: let your HANA describe the SQL (it resolves exactly as it would in the target
   tenant, because names and types match), then send the described `elements` plus the query to
   the target tenant. There only two calls happen: `cdssql/buildcqn` (the compiler; writes
   nothing) and `deploy/<SPACE>/base`, followed by the folder assignment.
4. Keep the stand-ins in step: a column change in the target means regenerating the stand-in.

## Local tables — no database user and no CLI

A local table goes through the **same deploy route**: CSN with `kind: entity`,
`modelingPattern` / `supportedCapabilities` = `DATA_STRUCTURE`,
`@DataWarehouse.primaryKey.indexType: INVERTED_INDIVIDUAL`, key columns `key: true` +
`notNull: true`, **no `query`**. The folder is assigned afterwards through the repository call
(`folderAssignment` = the *technical* folder name, found via `designObjects` with
`kind = sap.repo.folder` and the folder's `business_name`). Counter-check:
`_meta.dependencies.folderAssignment` in the `#repairedCsn`.

Filling such a table without a database user or CSV dialog: the OData `$batch` route of the Data
Editor, with change sets of ~100 rows (`../datasphere-sac-field-guide/DSP_PROGRAMMATIC_ACCESS.md` §1.5; without a change set the
behaviour differs between releases — verify on yours).

This is a **fourth POST target** outside the three in the safety net below. Enable it explicitly
and per table (own-prefix tables only, key-existence check first, `$count` afterwards). It
carries the §1.5 restrictions: attended only, and on a productive tenant only under the change
control described there.

## The safety net

Everything in `DSP_AGENT_OPERATING_PLAYBOOK.md` §2 applies and is not optional here: one browser
target by id, origin check, own prefixes only, no foreign creator, three allowed POST targets, one
object per call, status check before the next.

## Procedure on failure

- **A CDP error without a `result` does not mean "not deployed"** — a human navigating in the same
  tab aborts the evaluation while the deploy may already have completed. Check `status`, then
  repeat; the repeat answers `DEPLOYMENT_NOT_CHANGED` and finishes the follow-up steps (folder
  assignment, mirror).
- Test data without a database user through the Data-Viewer OData route (works for views without
  "Expose for Consumption"); always narrow with `$filter` / `$apply`.

## Limits

- You maintain a shadow schema. It drifts if you forget a change in the target.
- Types the stand-in cannot express exactly (exotic ABAP types) need a decision per case.
- It is a tool for *building* where you may build; it does not extend your rights.
