# Agent-operated SAP — driving SAC and Datasphere from an LLM agent

*Part of [Datenrösterei](../README.md). Sibling of [`datasphere-sac-field-guide/`](../datasphere-sac-field-guide/).*

What changes when the one driving SAP Analytics Cloud and SAP Datasphere is an **LLM agent with a
shell, a browser-automation channel and an API client** instead of a human with a mouse — and what
does not. The product knowledge is in the field guide; these notes are about the *operating model*:
getting a non-interactive session, driving the UI over the Chrome DevTools Protocol when no API
exists, the formats of stories and planning objects, generating rather than typing, deploying
without making a mess, and — the part that decides whether any of it is trustworthy — **verifying
afterwards that it actually took effect**.

The lens is the same as everywhere in this repository: **silent failure**, with one addition. An
agent is fast, patient and literal. It will happily deploy 200 views into the wrong space, trust a
`200 OK` that means nothing, or "fix" a model by delete-and-recreate. The notes are mostly guard
rails and read-back checks that make those mistakes loud.

## Reading order

| # | Document | Read it when |
|---|---|---|
| 1 | [`DSP_AGENT_OPERATING_PLAYBOOK.md`](DSP_AGENT_OPERATING_PLAYBOOK.md) | you let an agent drive Datasphere through CLI, API and browser — which channel for what, guard rails for productive tenants, the read-back catalogue (the general mindset also applies to SAC) |
| 2 | [`SAC_HEADLESS_ACCESS.md`](SAC_HEADLESS_ACCESS.md) | you need a non-interactive SAC session: authorization code + refresh token, bearer-to-session, cookie-harvest fallback, what a technical identity cannot do, client guard rails |
| 3 | [`SAC_BROWSER_AUTOMATION.md`](SAC_BROWSER_AUTOMATION.md) | no API exists or the API cannot prove the result: tab hygiene, UI5 model reads, trusted input, shadow DOM, drag and drop, popup blocker, discovering write verbs by interception |
| 4 | [`SAC_STORY_FORMAT.md`](SAC_STORY_FORMAT.md) | you read, patch or generate stories: envelope, entity graph, data binding, cache layers, the headless create path, scripts in the `@app` entity, rendering traps |
| 5 | [`SAC_THRESHOLDS_TRAFFIC_LIGHTS.md`](SAC_THRESHOLDS_TRAFFIC_LIGHTS.md) | thresholds do not colour in a generated story: the three things that must agree, `selectedDimensions`, the first-request problem |
| 6 | [`SAC_PLANNING_OBJECTS_API.md`](SAC_PLANNING_OBJECTS_API.md) | you create, validate, run and read back data actions, multi actions, models and versions as JSON objects |
| 7 | [`DSP_SPEC_DRIVEN_GENERATION.md`](DSP_SPEC_DRIVEN_GENERATION.md) | you generate Datasphere views, semantics and analytic models from a specification — mechanism, trap linter, deploy order, configuration instead of regeneration |
| 8 | [`DSP_DEPLOY_WITHOUT_DB_USER.md`](DSP_DEPLOY_WITHOUT_DB_USER.md) | you must deploy into a tenant where you have no database user |
| 9 | [`VERIFICATION_LOOPS.md`](VERIFICATION_LOOPS.md) | an agent writes to SAC and you need the loops that catch silent failure: write cycle, request capture, render checks, regression diffs, gates for generated text, claims discipline |
| 10 | [`DSP_AGENT_OPERATIONS_MONITORING.md`](DSP_AGENT_OPERATIONS_MONITORING.md) | what the agent deployed has to *stay* correct — content checks, dead-man switches, daylight-saving schedules, write-back parity |

Verification has two homes by product: the Datasphere read-back catalogue is
[`DSP_AGENT_OPERATING_PLAYBOOK.md`](DSP_AGENT_OPERATING_PLAYBOOK.md) §4, the SAC loops are
[`VERIFICATION_LOOPS.md`](VERIFICATION_LOOPS.md). Where a finding corrected a statement in the field
guide, the correction lives there and these documents link to it.

## Safety

Several documents describe **unsupported internal interfaces** (the SAC FPA layer, the story JSON,
Datasphere's `/dwaas-core/…` and `/deepsea/…` routes on a browser session). They are *attended build
automation*, not an integration path: no compatibility guarantee, user-context audit trail, no
vendor incident path. Behaviour changes with releases — re-verify. Test on copies in a
non-production tenant first; the guard rails in the playbook and in
[`SAC_HEADLESS_ACCESS.md`](SAC_HEADLESS_ACCESS.md) §8 exist because the failure mode of an agent is
a correct command against the wrong target. The
[no-warranty / liability disclaimer](../DISCLAIMER.md) applies to every file here.

## Conventions

- Placeholders in angle brackets; object names, tenants and identifiers are never real.
- ⚠️ marks something that fails silently.
- Evidence is tagged **[observed]** / **[field]** (measured on a live tenant), **[probe]**
  (controlled test), **[documented]** (SAP Help / API reference) or **[hypothesis]** / **[inferred]**
  (reasoned, not tested). SAC release observed: 2026.15 to 2026.21 — both products change quarterly.
- A reference to the field guide names the file (`SAC_APIS.md` §6 etc.); `§n` alone means the same file.

## What this is not

Not a framework and not a product. Everything here is a pattern that survived contact with real
tenants; the tooling that implemented it is deliberately not published.

## License

The prose is [CC BY 4.0](../LICENSE) like the rest of the repository. The documents contain short
code snippets (JavaScript, SQL, Python, request bodies); those are covered by the [MIT licence](LICENSE)
in this folder.
