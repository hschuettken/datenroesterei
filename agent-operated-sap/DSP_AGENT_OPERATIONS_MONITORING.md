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

Design that worked: the machine that holds the CLI login **pushes** the status to a webhook of the
monitoring workflow on a fixed cadence. If the pusher dies (machine off, CLI login expired) the
monitor reports *"status stale"* — a **dead-man switch**. Then a second, independent watcher
outside the workflow engine alerts when the monitor itself goes quiet (the workflow engine stopped
= silence = everything looks fine otherwise).

Rule: **a monitor has to be monitored** — by something that does not share its failure modes.

## 2. Alerting that people do not learn to ignore

- **Soft checks need two consecutive failing rounds** before an alarm; recovery sends a
  "all clear" that names the start of the incident. A single red round alone sends nothing.
- A hard-down check alarms at once, once, and does not repeat every round.
- **One digest instead of one reminder per check:** *"still failing"* with first-seen time, first
  cause and execution id. Reminders without the first cause are noise.
- A way to **silence until a timestamp** (the alarm is suppressed, the all-clear still goes out).
- **Test after every change of the flow** — the acceptance that worked: (1) normal run, all ok;
  (2) a forged failing push → red, no message; (3) second round → ALARM naming version, account,
  both values; (4) third round → no message; (5) a real push → ALL CLEAR with incident start;
  (6) dead-man threshold set to 0 → ALARM, then normal → ALL CLEAR.
  Mark test messages with a visible `[TEST]`.

## 3. Daylight-saving time takes a lap out of interval schedules

On the night the clocks go back, an interval job in **local time** can lose a whole hour: the
repeated hour is skipped. Reproduced: a cron library and a
`systemd` timer written with a local-time `OnCalendar` both skipped the repeated hour (for
example from `02:5x` summer time straight to `03:xx` winter time; `systemd-analyze calendar
--base-time=…` shows it for the timer). Every interval job on such a scheduler goes quiet for
the lost stretch, and only an external watcher notices.

Fix, as a rule:

- **Interval jobs** ("every 15 minutes", "minute 5 of every hour") run on **UTC**
  (workflow time zone = UTC; `… UTC` in `OnCalendar`);
- **Wall-clock jobs** ("03:15 before the working day") stay on local time, with the time zone set
  explicitly *inside* the logic wherever the business meaning is a local clock time;
- simulate the next two transitions with a virtual clock; a job scheduled inside the non-existent
  spring hour still runs once, an hour late — check that this is acceptable.

Datasphere's own schedules (§1.6 of `../datasphere-sac-field-guide/DSP_PROGRAMMATIC_ACCESS.md`) are UTC: safe for interval jobs; a wall-clock business job needs its cron adjusted at each DST change.

## 4. Round trip: SAC planning data back into Datasphere, with a parity gate

Pattern for planning versions that live in SAC but must be read by Datasphere analytic models
(the data export is the SAC side, a table in the space's Open SQL Schema is the landing, a view
over it is the Datasphere side):

- A job exports each plan version from SAC and compares a **fingerprint** (SHA-256 over the sorted
  rows) with the table content. Equal → **write nothing**. Different → **stage first**: load the exported rows into a staging
  table, validate completeness and parity there (row count and per-account sums against SAC;
  **abort on unexpected emptiness** or a drop in row count beyond an agreed tolerance, so a
  truncated or empty export can never replace good data), and only then `DELETE` + `INSERT` of
  that version from the staging table **in one transaction**. A second run reports "not written"
  for every version (idempotent). Develop this against a scratch landing table, not the one a
  productive view reads.
- **Parity gate** after each run: the sum per version × account (and per version × product group)
  must be equal in SAC (server-side aggregation), in the landing table **and** in the
  Datasphere view, tolerance one cent per row. Exit codes: 0 equal, 1 parity violated,
  2 technical error. Optionally also compare the actuals the view shows with the SAC actuals as a
  plausibility figure.
- **Negative test:** change one landing row by a small amount → the check names the figure, SAC
  value versus table value, and the next `run` heals the version, the following check is equal.
- Failure signatures worth putting in the runbook: `401` with an **HTML body** = bearer token
  expired or the custom-auth header missing (`../datasphere-sac-field-guide/SAC_APIS.md` §2); HANA `-10709 Connection failed` = the runner's
  public IP is not on the database allow-list; *"export empty"* = a version was deleted or renamed
  in SAC (the job's version list is stale); *view not deployed* = the chain of views is missing
  in the space.
- A scheduler's environment is not your shell's: a job that shells out (a container CLI, a vendor CLI) failed on
  its first run because the tool was not on the scheduler's `PATH`. Set `PATH` explicitly in the
  job.
- The SAC refresh token behind such a job expires (30 days in this setup): let the job warn from
  day 21, and put the renewal date into a calendar.

## 5. Quality views as a standing test suite

A model that is regenerated needs permanent self-checks: **reconciliation views** (a "quality"
layer) that compare an integrated figure against the individual models it should equal, and a
"does every table arrive somewhere" check (every source table reaches an analytic model, or
has a named consumer), and "do the cubes share their dimensions". They run in the same pipeline as
the deploy, not as a one-off; the verification around them: `DSP_SPEC_DRIVEN_GENERATION.md` §8.
