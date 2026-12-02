# sac-app-inventory: document an SAP Analytics Cloud application from what is actually built

> [!CAUTION]
> **Internal APIs. No warranty. Use at your own risk.**
>
> The default mode reads **only published SAC REST APIs**, read-only. The optional
> `--internal on` mode reads story, data action and multi action definitions over **internal,
> undocumented SAP endpoints**, the same calls the SAC web client makes. Those endpoints:
>
> - are **not part of the published API** and **not supported by SAP**,
> - can change or break with **any** quarterly release, without notice,
> - may **conflict with your SAP contract or API policy**. Check the contract before you use them.
>
> Use the internal mode **only on test or showcase tenants, and only with written approval** of
> the tenant owner. Everything in this folder is provided **"as is", without warranty of any
> kind**, without support and without liability to the extent permitted by law. It is not
> affiliated with or endorsed by SAP. See [DISCLAIMER.md](../DISCLAIMER.md).

`sac_app_inventory.py` reads one SAC application read-only: its stories, models, data actions and
multi actions. It writes a report plus fact files. An AI assistant can turn those files into
**technical documentation, a user guide, training material, test scenarios or release notes**.
Ready-made prompts are in [`prompts/`](prompts/). A second script,
[`sac_publish.py`](#presentable-deliverables-pdf-and-powerpoint), turns what the AI writes into PDF
documents and editable PowerPoint decks with a consistent layout.

- **Standalone.** One Python file, standard library only (Python 3.9+), no `pip install`.
- **Deterministic.** No AI inside the script. The same tenant state gives the same facts; only run
  timestamps and timings differ. `--rebuild` re-renders identical files from a saved `facts.json`.
  The AI only works on the files afterwards, never on the tenant.
- **Read-only.** GET requests on an allowlist of published paths. The HTTP client has no methods
  for PUT, PATCH or DELETE. In internal mode, two read verbs are added and nothing else.
  `--selftest` proves this offline.
- **No secrets in files you share.** Settings go into an INI file, credentials into environment
  variables or a separate env file. Personal user IDs are left out by default.

```
python sac_app_inventory.py --demo --out out_demo      # see every output without a tenant
```

## What it produces

| File | Content |
|---|---|
| `report.html` | Self-contained report with navigation, search filter, light/dark mode and a dependency graph (story → pages and dialogs → data/multi actions → models). Opens offline. |
| `userdoc_pack.md` | Fact pack for the user guide and training, per page and dialog: visible texts, controls with label and **effect**, dialog buttons and what they trigger, and the models a page reads. Effects include "opens dialog X", "runs data action Y", "filters by Z", "shows/hides …", "publishes" and "shows message …". Every line is tagged `[F]` (published API) or `[I]` (internal). |
| `techdoc_skeleton.md` | Skeleton of the technical documentation: profile, objects, data model, data flow (Mermaid), pages, calculations, data action steps, multi action chain, validation, coverage gaps. |
| `graph.mmd` | The dependency graph as Mermaid. It renders in most Markdown viewers. |
| `facts.json` | Every fact in structured form: the single source for the other files. |
| `objects.csv` | Stories, objects, dimensions, pages, controls and steps as one flat list, ready for a spreadsheet. |
| `manifest.json` | Every call with method, path, status, size and duration. Write calls are counted and must be 0. Includes a SHA-256 per raw file. |
| `raw/` | Raw responses. Optional (`--no-raw`). Never hand this folder to an AI. |
| *(later, from the prompts)* | `docs/*.md` as editable sources, and `docs/*.pdf` / `*.pptx` via `sac_publish.py` |
| `changes.md`, `changes.json` | Only with `--diff`: what was added, removed or changed between two runs, down to single controls, scripts and data action steps. |

## Published versus internal: what you get

| Content | `--internal off` (published APIs) | `--internal on` |
|---|---|---|
| Stories, folders, change dates, validity, query errors | yes | yes |
| Models per story, dimensions, attributes, measures, versions | yes | yes |
| Data actions, multi actions, dimensions as a list | yes (user token + name filter) | yes |
| Pages and dialogs, their texts, controls and the effect of each control | – | yes |
| Dialog buttons and what they trigger | – | yes |
| Which models each page reads | – | yes |
| Scripts, script objects, used scripting API, largest scripts | – | yes |
| Calculated and restricted measures of a story | – | yes |
| Data action steps including advanced formula code | – | yes |
| Multi action step chain | – | yes |

With published APIs only, you get an inventory and a glossary, but no screens. For a user guide,
add screenshots, saved page HTML and the specification. The prompts ask for them.

## Quick start

```
python sac_app_inventory.py --selftest                       # offline: safety net + renderers
python sac_app_inventory.py --write-config sac_app_inventory.ini
# edit the INI: [tenant] host + token_url, [selection] prefix
# one OAuth client of type "Interactive Usage" (redirect http://localhost:8080) is all you need;
# put its ID/secret into environment variables or sac_app_inventory.env (see HOWTO.md)

python sac_app_inventory.py --login --out out_public          # published APIs, your browser login
python sac_app_inventory.py --login --internal on --accept-internal-risk --out out_internal

python sac_app_inventory.py --rebuild out_internal --mask-tenant --no-code --out out_share
python sac_app_inventory.py --rebuild out_internal --diff out_internal_last_month
```

Then open the folder in your AI assistant and use a prompt from [`prompts/`](prompts/).

The full walkthrough is in **[HOWTO.md](HOWTO.md)**. It covers the OAuth clients, the
configuration, choosing the selection, the runs, saving pages, feeding an AI, comparing runs and
troubleshooting.

## Selecting "the application"

An SAC application is rarely one object. The script builds the selection from these switches,
combined:

| Switch | Effect |
|---|---|
| `--prefix DEMO_` | stories, data actions, multi actions and models whose name starts with the prefix |
| `--regex '^(DEMO\|SALES)_'` | the same with a regular expression |
| `--exclude 'TMP\|TEST\|COPY'` | leave out matching names (test copies, debug objects) |
| `--folder Sales` | only stories whose folder path contains the text |
| `--stories "Sales Planning,4F2A…"` | explicit stories by name or ID |
| (internal mode) | data actions and multi actions **referenced by the stories** are followed, even when their names do not match; `--no-follow` turns this off |

Rules:

- `--regex` wins over `--prefix`.
- Stories named in `--stories` are always included, even when the folder or exclude filter would
  drop them.
- Data actions, multi actions and models are found by **name** (prefix/regex), through the file
  repository, which needs a user token. With `--folder` or `--stories` alone, the published mode
  therefore lists no planning objects.

## Examples of what the AI then writes

The [`prompts/`](prompts/) folder has six ready-to-paste prompts:

| Prompt | Result |
|---|---|
| `01-TECHNICAL-DOCUMENTATION` | technical documentation with data model, data flow, design and open points |
| `02-USER-GUIDE` | user guide for planners: page by page, dialog by dialog, typical workflows |
| `03-TRAINING-MATERIAL` | trainer guide, module plan, exercises, slide outline, quiz with answer key, cheat sheet |
| `04-TEST-SCENARIOS` | acceptance test cases derived from the documented click sequences |
| `05-RELEASE-NOTES-FROM-DIFF` | user-facing release notes and technical change log from `changes.md` |
| `06-COMPARE-PUBLIC-VS-INTERNAL` | what the published APIs alone give versus the internal mode |

The prompts deliver **PDF and PowerPoint**, with Markdown as the editable source:

- user guide, technical documentation, test specification and release notes as PDF,
- training as an editable slide deck plus handouts and a one-page cheat sheet,
- the comparison and the release notes each with a short deck for the meeting.

Every prompt starts with an **intake step**. The agent lists what it found and then asks you
for the material that makes the document better: screenshots, saved pages, the original
specification (BRS, functional or technical spec), process descriptions and roles, the glossary,
the audience and the template. All of it is optional, and the more you give, the better the
result. Every statement in the output carries its source. Anything without a source becomes an
open point instead of a guess, and contradictions between the spec and the build are flagged.

## Presentable deliverables: PDF and PowerPoint

Generated documents tend to look generated when the AI also does the layout: gradients, emoji,
icon soup, a "Thank you" slide. Here the work is split:

- **The agent writes content only**, as Markdown that follows [`prompts/STYLE-GUIDE.md`](prompts/STYLE-GUIDE.md):
  no filler words, action titles on slides, real screenshots, a source on every statement.
- **`sac_publish.py` does the layout**, deterministically and always the same way:

| Command | Result |
|---|---|
| `python sac_publish.py doc docs/USER-GUIDE.md` | PDF (A4 or Letter) with cover page, numbered chapters, contents, running header, page numbers, figures with captions, callouts for notes, warnings and open points |
| `python sac_publish.py doc CHEAT-SHEET.md --layout compact` | one-page, two-column quick reference |
| `python sac_publish.py slides docs/training/SLIDES.md` | 16:9 deck as **editable .pptx** and as PDF. Layouts: title, section, bullets, two-column, image, statement, agenda. Speaker notes included, source tags moved into the notes. |
| `python sac_publish.py check docs/` | flags filler phrases, emoji, overfull slides, topic-label slide titles and missing images before you publish |

- **Your corporate look.** Set the accent colour, logo, footer label, font and paper size, or
  pass a corporate **.pptx template**, whose masters and layouts are then used. All of this goes
  in the `[publish]` section of the INI or on the command line.
- **Customer copy.** `--tags hide` removes the source tags from the PDF.
- **Requirements.** PDF printing uses the Edge or Chrome that is already installed: Edge ships with
  Windows, and the script finds it automatically. The `.pptx` needs `pip install python-pptx`.
  Without it, the deck is still produced as PDF.
- **Examples.** [`examples/`](examples/) has a sample user guide, slide deck and cheat sheet in
  the expected format. They use a made-up application. The rendered results are in
  [`examples/rendered/`](examples/rendered/): `USER-GUIDE.sample.pdf`, `SLIDES.sample.pdf` and
  `.pptx`, and `CHEAT-SHEET.sample.pdf`.

## Safety net

- `Client._check_get` allows GET requests only on allowlisted published paths. Fact data
  (`FactData`) and master data values are never requested, only structures.
- `Client.internal_post` allows only `contentlib.getContent` and `objectmgr.readObject`. It works
  only with `--internal on` **and** `--accept-internal-risk` on the command line. The consent
  cannot be stored in the config file, so it has to be given again for every run.
- Redirects are never followed, so a token or client secret cannot be passed on to another host.
  The host must be a bare host name and the OAuth endpoints must use `https://`.
- Story, model and object IDs are validated before they go into a URL, and raw file names are
  sanitised. Session cookies are used only for the internal user calls.
- The client has no methods for PUT, PATCH or DELETE.
- `--selftest` runs offline. It checks that write verbs, fact data paths and internal calls in
  off mode are refused before anything is sent, then renders every output from the demo data.
- `manifest.json` counts write calls to the tenant API. They must be 0. OAuth token requests are
  not part of this log.
- A throttle sets a minimum interval between calls (`--min-interval`, default 0.5 s).

The script reads metadata, not business data. Story texts, labels, script code and formulas are
metadata, but they can still be confidential. For a shareable copy, use `--no-code` and
`--mask-tenant`, and never pass `raw/` on.

## License

MIT, see [LICENSE](LICENSE). Provided as is, without warranty. The repository-wide
[disclaimer](../DISCLAIMER.md) applies in addition.

SAP and SAP Analytics Cloud are trademarks of SAP SE. This is independent work, with no
affiliation to or endorsement by SAP.
