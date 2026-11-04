# Keeping agent-built Datasphere pipelines correct — monitoring, schedules, write-back

*Part of [agent-operated-sap](README.md). [field] unless marked.*

Deploying is the easy half. Everything an agent builds then has to **stay** right while nobody is
looking — and the checks themselves are code that can break silently.

## 1. Check the content, not only the run

A monitor that reads the state of a task chain ("last run succeeded, 20 minutes ago") says
nothing about the *content* of the persisted views the chain maintains. Measured gaps of a first
version:

- the **persistence state** (row count, `latestUpdate`) is only available from the persistence
  monitor, i.e. a browser session — the chain monitor checks the *run*, not the data;
- reading chain status needs the CLI's OAuth login, which lives on one machine, not in the
  workflow engine.

Design that worked: the machine that holds the CLI login **pushes** the status to the monitoring
system on a fixed cadence. If the pusher dies (machine off, login expired) the monitor reports
*"status stale"* — a **dead-man switch**. A second, independent watcher outside the monitoring
system alerts when the monitor itself goes quiet (a stopped monitor looks like silence, and
silence looks like "all fine").

Rule: **a monitor has to be monitored** — by something that does not share its failure modes.

## 2. Alerting that people do not learn to ignore

- **Soft checks need consecutive failing rounds** before an alarm; recovery sends an
  "all clear" that names the start of the incident. A single red round alone sends nothing.
- A hard-down check alarms at once, once, and does not repeat every round.
- **One digest instead of one reminder per check:** *"still failing"* with first-seen time and
  first cause. Reminders without the first cause are noise.
- A way to **silence until a timestamp** (the alarm is suppressed, the all-clear still goes out).
- **Test the alarm path after every change of the flow** with a forged failure and a forced
  stale status; check alarm, de-duplication and all-clear. Mark test messages visibly.

## 3. Daylight-saving time takes a lap out of interval schedules

On the night the clocks go back, an interval job in **local time** can lose the repeated hour
on some schedulers. Rule of thumb:

- **Interval jobs** ("every N minutes") run on **UTC**;
- **Wall-clock jobs** ("before the working day") stay on local time, with the time zone set
  explicitly inside the logic wherever the business meaning is a local clock time;
- simulate the next two clock changes with a virtual clock; a job scheduled inside the
  non-existent spring hour may run late — check that this is acceptable.

Datasphere's own schedules (§1.6 of `../datasphere-sac-field-guide/DSP_PROGRAMMATIC_ACCESS.md`) are UTC: safe for interval jobs; a wall-clock business job needs its cron adjusted at each DST change.

## 4. Round trip: SAC planning data back into Datasphere

Generic pattern for planning versions that live in SAC but must be read by Datasphere analytic
models (SAC export → landing table in the space's Open SQL Schema → view over it):

1. **Stage:** export each plan version and load it into a staging table, never straight into the
   table a productive view reads.
2. **Validate completeness and parity** on the staged data: row count and key totals against
   SAC; abort on unexpected emptiness or a drop beyond an agreed tolerance, so a truncated or
   empty export can never replace good data.
3. **Replace** that version from staging (`DELETE` + `INSERT`) in one transaction. Skip the write
   when the content is unchanged, so a repeated run is idempotent.
4. **Alert** when SAC, landing table and Datasphere view disagree beyond the agreed tolerance,
   naming the figure and both values; test it once with a deliberate small change.

Operational notes: a job that shells out to a CLI should set its environment (`PATH`, credentials)
explicitly, because a scheduler's environment is not your shell's. Refresh tokens and similar
credentials behind such a job expire: warn well before expiry and calendar the renewal. Typical
failure classes worth a runbook line: expired bearer token (an HTML login page instead of JSON),
database allow-list rejecting the runner, a stale version list, a missing view.

## 5. Quality views as a standing test suite

A model that is regenerated needs permanent self-checks: **reconciliation views** (a "quality"
layer) that compare an integrated figure against the individual models it should equal, and a
"does every table arrive somewhere" check (every source table reaches an analytic model, or
has a named consumer), and "do the cubes share their dimensions". They run in the same pipeline as
the deploy, not as a one-off; the verification around them: `DSP_SPEC_DRIVEN_GENERATION.md` §8.
