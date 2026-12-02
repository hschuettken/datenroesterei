# HOWTO: from an SAC application to documentation, step by step

> [!CAUTION]
> **Internal APIs. No warranty.** `--internal on` uses undocumented, unsupported SAP endpoints.
> Use it only on test or showcase tenants with written approval, and check your SAP contract
> first. Everything here is provided as is, without warranty of any kind. See [README.md](README.md)
> and [DISCLAIMER.md](../DISCLAIMER.md).

This guide takes you from zero to a finished user guide. The tenant work is done once by someone
with SAC admin rights (step 1). After that, every run is a single command.

## 0. What you need

- Python 3.9 or newer (`python --version`; on Windows often `py`). Nothing to install.
- SAC admin rights once, to create the OAuth clients. Alternatively, ask your SAC admin for them.
- An AI coding assistant that can read and write files in a folder, for steps 7 and 8.
- A run makes a few dozen calls, more for large applications, paged lists or many models, with a
  throttle of 0.5 s between calls.

## 1. Create the OAuth client (once, in SAC)

In SAC: **System → Administration → App Integration → OAuth Clients → Add a New OAuth Client**.

`--login` is itself an OAuth login (authorization code flow). It therefore needs **one** OAuth
client, of type *Interactive Usage*. A browser session alone is not enough, because the script
cannot use the session cookies of your browser.

| Client | Purpose / grant | What it gives the script |
|---|---|---|
| **User client** (needed) | "Interactive Usage", authorization code; redirect URI `http://localhost:8080` | **everything**, with the rights of the logged-in user: inventory, models, structure, versions, data actions and multi actions, and internal mode. This one client is enough for every mode. |
| **Technical client** (optional) | "API Access", client credentials | unattended runs without a person (e.g. a scheduler), but only the published part. It does not list data actions or multi actions, because a technical user sees only its own "My Files", and it cannot use internal mode. |

On the same admin page, note the **token URL**
(`https://<tenant>.authentication.<region>.hana.ondemand.com/oauth/token`). The script needs it.

If you also create the technical client, select the API access scopes for story listing, data
import, data export and user provisioning. The scope names differ slightly between releases.

When both clients are configured, the script uses the technical token for the published inventory
calls and the user token for everything else. The results are the same either way. Only the
tenant statistics can differ slightly, because the user may see private stories.

## 2. Settings file (no secrets)

```
python sac_app_inventory.py --write-config sac_app_inventory.ini
```

This writes a commented template. Fill in at least:

```ini
[tenant]
host = <tenant>.<region>.hcs.cloud.sap
token_url = https://<tenant>.authentication.<region>.hana.ondemand.com/oauth/token

[selection]
prefix = DEMO_
exclude = TMP|TEST|COPY
```

Precedence is: command line, then environment, then INI. Every INI setting has a command-line
switch (`--help`). The script refuses unknown keys in the INI, and it points out keys that look
like credentials. The consent for the internal mode (`--accept-internal-risk`) cannot be stored in
the INI. It must be given on the command line for every run.

## 3. Credentials (environment or env file, never the INI, never the command line)

| Variable | Meaning |
|---|---|
| `SAC_USER_CLIENT_ID`, `SAC_USER_CLIENT_SECRET` | user client (needed). Use `--login` to open the browser once per run. |
| `SAC_CLIENT_ID`, `SAC_CLIENT_SECRET` *(optional)* | technical client, for unattended runs |
| `SAC_USER_REFRESH_TOKEN` *(optional)* | for unattended runs instead of `--login`. Treat it like a password: it acts with the full rights of that user. |
| `SAC_USER_TOKEN` *(optional)* | a ready-made bearer token, e.g. for a quick test |
| `SAC_HOST`, `SAC_TOKEN_URL` *(optional)* | override the INI |

You can either set them in the shell or put them as `KEY=VALUE` lines into
`sac_app_inventory.env` next to the script (or pass `--env-file <path>`). The env file may contain
only the variables listed above, and the script refuses any other key. The script prints only the
file name, never the values. The bundled `.gitignore` keeps `*.env` and the output folders out
of Git. A template is in [`sac_app_inventory.example.env`](sac_app_inventory.example.env).

## 4. Check the safety net and see the output, without a tenant

```
python sac_app_inventory.py --selftest
python sac_app_inventory.py --demo --out out_demo
```

Open `out_demo/report.html`. This is a made-up application, but every section, the dependency
graph and all fact files look as they will for your application.

## 5. Run against the tenant

```
# A. Published APIs only, with your login. Policy compliant.
python sac_app_inventory.py --login --out out_public

# B. The same, unattended, with the technical client only (no data/multi action list, no versions)
python sac_app_inventory.py --out out_public

# C. Internal mode (test/showcase tenant, with approval): pages, dialogs, controls, scripts
python sac_app_inventory.py --login --internal on --accept-internal-risk --out out_internal
```

Each run ends with `N calls, M not OK, write calls: 0`. Then check:

- **Application: 0 stories.** The selection did not match. Check `prefix`/`regex`, or use
  `--stories "<name>"` to test.
- **"not OK" calls.** Look them up in the *Call log* section of the report. Typical causes are a
  missing scope or a model that is not exposed for data export (live/seamless models have their
  structure in the source system).
- **No data actions listed.** The file repository needs a user token. Use `--login`.

Useful switches:

| Switch | Effect |
|---|---|
| `--folder Sales` | only stories in folders whose path contains "Sales" |
| `--stories "Sales Planning"` | add explicit stories by name or ID |
| `--no-follow` | internal mode: do not read referenced objects outside the selection |
| `--full-filerepo` | tenant statistics over all object types (slow on large tenants) |
| `--min-interval 1.0` | slower, gentler on the tenant |
| `--title "Sales planning"` | report title |
| `--formats html,pack` | write only some of the outputs |
| `--show-people` | include the user IDs in created by / changed by. Off by default. |

## 6. Read the report

`report.html` opens offline in any browser:

- **Overview**: the mode banner (green: published, red: internal), key figures and write calls
  (must be 0).
- **Dependency graph**: which page opens which dialog, which button runs which data or multi
  action, which data action writes into which model.
- **Pages and dialogs** (internal mode): one card per page and per dialog, with the models it
  reads, its texts, the dialog buttons and every control with its effect.
- **Scripts**: the largest scripts, the scripting API used, global variables and all code.
- **What the published APIs cover**: a coverage table for this run.
- **Call log**: every request.

Use the filter box at the top to search all tables and cards, for example for a model name or a
button label.

## 7. Collect what the script cannot see (optional, but the more the better)

Next to the run folders, create an `inputs/` folder:

```
inputs/
  screenshots/   one screenshot per page and dialog (PNG/JPG), file name = page title
  pages/         pages saved from the browser (Ctrl+S, "Webpage, complete" or MHTML)
  specs/         BRS, functional spec, technical spec, concept papers
  process/       process description, planning calendar, roles, RACI
  glossary/      business terms, KPI definitions
  templates/     your document template or style guide
  training/      audience, existing training material, FAQ, typical tickets
```

All of it is optional. Each item fills a specific gap:

- Screenshots give "what you see" for each step.
- The specification gives purpose and business rules. The agent also compares it with what was
  actually built and flags differences.
- Process documents give workflow chapters and roles.
- With published APIs only, saved pages and screenshots are the **only** source for screens and
  clicks.

## 8. Let the AI write the documents

1. Open your AI coding assistant in the folder that contains `out_public/`, `out_internal/` and
   `inputs/`.
2. Paste one prompt from [`prompts/`](prompts/), e.g. `02-USER-GUIDE.md`.
3. The agent first lists what it found and asks **once** for missing material: screenshots,
   spec, audience, template. Add files to `inputs/` and answer, or just say `go`.
4. The output lands in `docs/`, with a source tag on every statement and an open-points list.

5. The agent then publishes: `sac_publish.py check`, followed by `doc` / `slides`. You get PDF
   and PPTX next to the Markdown. To change wording later, edit the Markdown and run
   `sac_publish.py` again; there is no need to ask the AI again.

Headless, without questions (missing inputs become open points):

```
claude -p "$(cat prompts/02-USER-GUIDE.md)" --allowedTools "Read,Write,Glob,Grep"
```

Ground rules that every prompt enforces:

- Files only: the agent never calls SAC and never runs the script.
- It never opens `*.env` and never reads `raw/`.
- No business numbers and no personal names.
- Nothing is invented from general SAC knowledge.

## 8b. Presentable PDF and PowerPoint, in your corporate look

```
pip install python-pptx                       # once, for .pptx (PDF works without it)
python sac_publish.py check docs/
python sac_publish.py doc docs/USER-GUIDE.md --accent "#004b87" --logo inputs/templates/logo.png --label "Internal"
python sac_publish.py slides docs/training/SLIDES.md --pptx-template inputs/templates/corporate.pptx
python sac_publish.py doc docs/USER-GUIDE.md --tags hide --out-dir docs/customer    # without source tags
```

- Put permanent settings into the `[publish]` section of `sac_app_inventory.ini`.
- PDF printing finds Edge or Chrome automatically. Otherwise set `SAC_PUBLISH_BROWSER=<path>`.
- Corporate template: save it as a normal `.pptx` (not `.potx`). Its example slides are dropped,
  and its layouts "Title Slide", "Title and Content", "Section Header" and "Two Content" are used.
  Without a template, a neutral built-in layout is used: white, one accent colour, thin rule, page
  numbers.
- Formats and writing rules: [`prompts/STYLE-GUIDE.md`](prompts/STYLE-GUIDE.md). Samples are in
  [`examples/`](examples/).

## 9. Share results safely

```
python sac_app_inventory.py --rebuild out_internal --mask-tenant --no-code --out out_share
```

`--rebuild` re-renders all outputs from `facts.json` without calling the tenant. `--mask-tenant`
replaces the host name, `--no-code` drops script code, and user IDs are dropped unless you pass
`--show-people`.

Always use a **fresh** `--out` folder for a shareable copy. The script never deletes anything, so
files left in a reused folder stay there (it warns if it finds `raw/`). Hand on the rebuilt folder,
but **not** `raw/`, which `--rebuild` does not copy. Even then, labels, texts and formulas are
metadata of your application and may be confidential.

## 10. Document changes over time

```
python sac_app_inventory.py --login --internal on --accept-internal-risk --out out_2026_06
python sac_app_inventory.py --rebuild out_2026_06 --diff out_2026_05
```

`changes.md` lists added, removed and changed objects, pages, controls, dialog buttons, scripts
(by hash), calculations, data action steps and dimensions. Feed it to
`prompts/05-RELEASE-NOTES-FROM-DIFF.md` for release notes, and to see which training and test
sections must change.

## 11. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `token request failed: HTTP 401` | wrong client ID or secret, or wrong token URL (it must be the tenant's `…/oauth/token`) |
| Technical calls return 401/403 | the client lacks the scope; re-check the API access selection of the OAuth client |
| File repository empty, no data actions | a technical token sees only its own "My Files". Add `--login` (user client) |
| `--login`: browser opens, nothing happens | redirect URI of the user client must be exactly `http://localhost:<port>`; port busy → `--port 8081` and adjust the client |
| Connection hangs at start | network/proxy. The script prefers IPv4 and honours `HTTPS_PROXY`; check the firewall |
| Story shows `no entities (unknown story format)` | very old story format or a format change in a new release (internal mode is unsupported) |
| A control shows no effect | the effect is read from the script text with patterns; dynamic calls (names built at runtime) are not resolved. Treat the effects as a strong hint, verify by clicking |
| A control shows an effect that only happens sometimes | effects inside `if` branches are listed without their condition (comments are ignored). Verify by clicking |
| `502`/`503`/`504` in the call log | transient gateway error of the tenant; the script retries once. Run again later |
| `unexpected format, not read` under errors | an object ID did not pass validation and was skipped on purpose |
| `Pages in search index: none` | normal: the published search index rarely contains pages |

## 12. Limits, honestly

- Effects of controls are **derived** from the script code with patterns. They are reliable for
  direct calls (`Popup.open()`, `DataAction.execute()`, `setDimensionFilter("…")`), but they are
  blind to logic computed at runtime, and they do not show the conditions under which a call runs.
- The dependency graph shows a data action's **default model**, not proof of what it writes.
- The diff marks a run as incomplete when calls failed or the selection differs. In that case,
  "removed" can also mean "not read".
- Live and seamless models expose no structure through the data export service. Document them
  from the source system.
- The internal story format is not documented. A new SAC release can change it. The parser
  degrades per story (an error entry) instead of failing the run.
- The script describes what is **built**, not what was **intended**. The intent comes from your
  specification, and the prompts compare the two.
