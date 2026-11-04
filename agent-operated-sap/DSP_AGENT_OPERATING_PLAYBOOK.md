# Operating SAP Datasphere with an agent — channels, guard rails, read-back

*Part of [agent-operated-sap](README.md). Evidence tags: [field] observed on live tenants,
[probe] controlled test, [inferred] untested.*

Product facts (OAuth model, CLI, internal routes) are in
`../datasphere-sac-field-guide/DSP_PROGRAMMATIC_ACCESS.md`. This document is about how to *combine*
them when the operator is an agent.

---

## 1. Which channel for what

| Job | Channel | Why |
|---|---|---|
| Read the **deployed** definition of an object | CLI `objects <type> read` | it returns the deployed CSN — the right verification source; a file copy in a repository may be stale |
| Create/update views, tables, models, task chains at scale | CLI where an OAuth client exists; the browser-session deploy route (`/dwaas-core/deploy/<SPACE>/base`) where not | the session route returns the real compiler error; the public endpoint often answers only "Failed to deploy" |
| Ad-hoc data (counts, samples) | consumption OData with a bearer token, or the Data-Viewer route on the session, or the Open SQL Schema | the CLI has **no** `query` |
| Anything only the UI can do | browser automation (CDP) with *real* input events | e.g. drawing associations on a SQL view, running a transformation flow, opening a hierarchy editor |
| Persist / execute / schedule | `directexecute` for views and data flows; CLI for task chains | `TASK_CHAINS/EXECUTE` is a 403 on the API — the CLI starts a chain under a user identity |

**Drive in one channel, verify in the other.** Make a change in the UI and confirm it with a
CLI read — or deploy through the API and open the object in the UI. Two independent paths
catch what a single path hides: a save that did not register, a deploy that did not publish, an
association the UI shows but the CSN does not carry.

**The browser is an SSO passthrough, not a token source.** The web session is a cookie
(`httpOnly`, session-scoped); there is no bearer token in storage to borrow. A live, logged-in
tab is useful for exactly one thing — silently approving the authorize URL of a *pre-registered*
OAuth client — after which the CLI runs unattended until the refresh token expires (about 30
days; it does not renew itself). Plan a monthly re-login as routine, and do it in a tab that has
no unsaved work (navigating away from a modeler tab raises a `beforeunload` lock).

---

## 2. Guard rails for a production tenant

The agent's failure mode is not malice, it is **a correct command against the wrong target**.
Build the tooling so that a wrong write is *impossible*, not merely unlikely. A deploy tool for a
productive tenant should enforce all of the following in code:

1. **Exactly one browser target, by id, and its origin is checked** before every call. Never
   match a tab by URL substring: on a shared browser the first hit may be someone else's tab, or
   — in the same browser — a *different tenant* that happens to run the same scripts (a
   development tenant and a production tenant under different ports).
2. **A naming allow-list.** The tool refuses any object whose name does not start with one of its
   own prefixes.
3. **Never touch an object whose `creator` is somebody else.** Check it before the write.
4. **A closed list of POST targets** — the same three calls the Data Builder itself makes:
   compile (`buildcqn`, writes nothing), deploy (`deploy/<SPACE>/base`), and the repository call
   that files the object into a folder. Nothing else can be posted. (Loading table content
   through the Data Editor's `$batch` is a separate, explicitly enabled fourth target, attended
   only: `DSP_DEPLOY_WITHOUT_DB_USER.md`.)
5. **One object per invocation**, status checked (`#objectStatus = 1`) before the next.
6. **A separate, read-only helper** for inspection that can only `GET` and **refuses an empty
   `ids=`** (an empty list returns the CSN of the *entire* space).
7. **A folder allow-list**: build only into the agreed folder; the human's objects stay alone.

Related: a development session and a production session in the **same browser** is an accident
waiting to happen. Any script with a default port that points at "the" tenant should carry a
guard that refuses to run unless the tab it finds is on the expected host.

**Never `kill` by command-line pattern.** A pattern that also occurs in the current shell's own
command line kills the shell; on a host shared with other agents it kills *their* processes.
Kill by captured PID.

---

## 3. Deploying in bulk — what actually went wrong

The consolidated failure list of repeated full runs (stale tab id, `401` as token renewal, hung
deploy, analytic models as a separate path, folders not passed through) is
`../datasphere-sac-field-guide/DSP_PROGRAMMATIC_ACCESS.md` §2.6 and §1.2 — none of those failures was in the data. The one item
that belongs to the agent's side rather than the product's:

- **`MISSING_DEPENDENCY` looks like a modelling error and is usually an ordering error.** The deploy
  order is semantic — texts → hierarchies → dimensions → harmonised → facts → logic → quality — and
  a generator should write that order down and the deploy tool should follow it
  (`DSP_SPEC_DRIVEN_GENERATION.md` §4).

---

## 4. The read-back catalogue — "the call succeeded" is not the signal

Each line is an operation that reported success and had not done what you wanted. An agent should
run the check in the right column as part of the operation, not as an afterthought.

| Operation | What it reported | What had happened | Read-back |
|---|---|---|---|
| CLI `views create` with SQL text only | `Saved and deployed` | an **empty shell**: no `query`, 0 rows forever | read the deployed CSN: `query` and `elements` present |
| Deploy route for an analytic model | `saveSucceeded: true` | validation failed, object saved as failed | `#objectStatus == 1`, no failed `deploymentExecutionStatus` |
| `analytic-models update` with unchanged content | exit 0, empty output | nothing deployed, "Deployed On" unchanged | compare deployed timestamp; press Deploy after dimension changes |
| `$batch` with several rows, no change set | HTTP 200 (first row only) or HTTP 500 from row 2 — **verify on your release**, see `../datasphere-sac-field-guide/DSP_PROGRAMMATIC_ACCESS.md` §1.5 | rows missing | put the rows in a change set; counted read afterwards |
| Parallel `$apply` counts | HTTP 200, `n: 0` | server-side timeout returned an empty aggregate | sequential loop; every zero cross-checked with `$top=1` |
| Computed decimal in a fact | deployed | `scale: 0` — SAC rounds each record | read `elements.<M>.scale` of the deployed CSN |
| Object created via CLI | success | landed in the space root | list the folder after the run |
| Scheduled chain, old consent | chain "exists" | every node `FAIL_CONSENT_EXPIRED` | `tasks consent get` |
| Persisted view | green tick | snapshot weeks old | monitor timestamp / row count |
| Delete + create of an analytic model | success | new object id: every bound story lost its binding (`SAC_BROWSER_AUTOMATION.md` §7) | never; `update --technical-name` |
| CDP evaluation aborted by a human navigating | CDP error, no `result` | the deploy may have succeeded | object status, then retry |
| Folder assignment with an unknown folder name | success | ignored, object stays in root | list folder |

**The principle:** an HTTP status is evidence about the *transport*. Evidence about the *state*
comes from reading the state — the deployed CSN, the object status, a counted query.

---

## 5. Things an agent should not be left to decide alone

- **Anything destructive on a productive tenant.** Propose; the human deletes. (Deleting through
  the UI under automation also has its own traps — swallowed multi-select clicks, a dialog that
  opens only on the second click, a search index that lags 10–30 s.)
- **Changing an object that someone else created**, and any object outside the agreed prefixes
  and folder.
- **Re-creating a model "to fix it".** The new object id breaks every story bound to the old one,
  with no error.
- **Sizing and schedules that consume shared memory** (persisting large views, full-load
  `UPSERT` — see `../datasphere-sac-field-guide/DSP_KNOWLEDGE.md` §14).

---

## 6. Writing it down is part of the job

An agent session ends and its context is gone. What survives is what was written to a file in a
repository. Two habits paid for themselves repeatedly:

- a **session log** (what was done, what was verified, what is still open) in the repository
  next to the work, not in the chat — compaction-proof;
- a **structured list of open decisions** for the human, with options, instead of prose scattered
  through the conversation.
