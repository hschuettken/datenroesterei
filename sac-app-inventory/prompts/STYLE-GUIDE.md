# Style guide for every generated document

Every prompt in this folder tells the agent to read this file first. The agent writes **Markdown
only** and never designs anything itself. `sac_publish.py` then turns the Markdown into PDF and
PowerPoint, with one fixed, calm layout. That division of labour is what keeps the result from
looking generated: content from the agent, form from the tool.

## 1. Writing: sound like a careful colleague, not like a brochure

- Write what the reader must do or know. Cut any sentence that would fit every application.
- No introductions about "today's fast-paced world", no closing "In conclusion" paragraph, no
  summary of what you just said.
- No marketing words: *seamless, unlock, empower, leverage, robust, streamline, cutting-edge,
  holistic, journey, elevate, game-changer, best-in-class, delve*. `sac_publish.py check` flags
  them.
- No emoji, no exclamation marks, no decorative icons, and no ASCII art.
- Use concrete nouns from the application: page titles, button labels, model names. Quote UI texts
  verbatim in their original language, e.g. click **"Speichern"**.
- Use the imperative for steps ("Click **Save**."), one action per step, and the visible result
  after the step where it matters.
- Write headings in sentence case. Keep them short and specific: "Copy actuals into the plan",
  not "Overview" or "Introduction".
- Prefer tables to bullet lists when items have the same attributes (page, purpose, actions).
- Numbers only from sources, never from the tenant's business data. Never invent example figures.
- When a fact is missing, do not fill it with generic SAC knowledge. Write an open point.
- Use the same term for the same thing throughout, from the glossary if one exists.

## 2. Document format (for `sac_publish.py doc`)

Start every document with a front-matter block. The publisher builds the cover page from it:

```
---
title: Sales planning: user guide
subtitle: How to enter, calculate and publish the quarterly plan
doctype: User guide            # shown above the title: User guide, Technical documentation, ...
version: 0.9 (draft for review)
date: 2026-06-01
audience: Regional planners
application: DEMO_Sales_Planning
confidential: Internal         # footer label on every page
---
```

Then write plain Markdown:

- One `# Title`. The cover shows it, and the publisher drops it from the body.
- Use `##` for chapters and `###` for sections. The publisher numbers them and builds the table of
  contents, so do not number headings yourself.
- Tables use the normal pipe syntax. Keep cells short.
- Figures go on a line of their own, with the alt text as the caption:
  `![Plan entry page with the three action buttons](../inputs/screenshots/plan-entry.png)`.
  Paths are relative to the Markdown file. Use real screenshots from `inputs/screenshots/` only,
  never stock images, illustrations or AI-generated pictures.
- Callouts are block quotes that start with a bold keyword:
  `> **Note:** …`, `> **Warning:** …`, `> **Open point:** …`.
- Source tags such as `[F]`, `[I]`, `[S:plan-entry.png]` and `[D:spec.pdf]` stay at the end of
  the sentence. The publisher shows them small and grey, or hides them with `--tags hide` for a
  customer copy.
- For one-page cheat sheets, use short `##` blocks, tables and lists, and publish with
  `--layout compact` (two columns, no cover).

## 3. Slides (for `sac_publish.py slides`)

```
---
title: Sales planning - key-user training
confidential: Internal - training material
---

<!-- layout: title -->
# Sales planning
## Key-user training
Module 1: from region selection to a published plan

---
# Plan entry: enter quantities, values follow automatically
- Quantities per product and month [I]
- **Calculate values** runs `DEMO_DA_VALUE` [I]

Notes: Demonstrate with one product first.
```

- A line `---` separates slides. Choose the layout with `<!-- layout: … -->` in the slide:
  `title`, `section`, `bullets` (default), `two-column` (split the columns with a line `|||`),
  `image` (screenshot left, text right), `statement` (one key message), `agenda`.
- **Action titles:** the title states the message in a full sentence, e.g. "Copy actuals is
  optional, Calculate values is not". Topic labels such as "Copy actuals" are not titles.
- Keep a slide to 6 bullets and about 60 words at most. If there is more, use two slides or move
  it to the speaker notes. `check` flags overfull slides.
- Speaker notes start with `Notes:` and run to the end of the slide. Put the explanation, the
  demo steps and the questions for the audience there, not on the slide.
- Source tags on slides are moved into the speaker notes automatically.
- Use about one `section` slide per module. Avoid the decorative "Thank you" slide; end on the
  key message (`statement`) or on the next steps.

## 4. Publish

```
python sac_publish.py check docs/                                   # filler words, overfull slides, missing images
python sac_publish.py doc docs/USER-GUIDE.md                        # -> .html + .pdf
python sac_publish.py doc docs/training/CHEAT-SHEET.md --layout compact
python sac_publish.py slides docs/training/SLIDES.md                # -> .html + .pdf + .pptx
python sac_publish.py doc docs/USER-GUIDE.md --tags hide --out-dir docs/customer   # copy without source tags
```

Fix every `check` finding before publishing. If no browser is found, the publisher writes HTML
only; say so in your report. If python-pptx is missing, it skips the `.pptx`; say so too, and do
not try to build slides another way.

Corporate look: the accent colour, logo, footer label, font and a corporate PowerPoint template
come from the `[publish]` section of `sac_app_inventory.ini`, or from `--accent`, `--logo`,
`--label`, `--font` and `--pptx-template`. If `inputs/templates/` contains a `.pptx`, pass it with
`--pptx-template`.

See `examples/` for a complete user guide, slide deck and cheat sheet in this format.
