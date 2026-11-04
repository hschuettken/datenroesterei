# SAC — Driving the UI Over the Chrome DevTools Protocol

> For the cases where no API exists or the API cannot prove the result: an agent controlling a
> real, logged-in Chrome through the DevTools Protocol (CDP). Everything here was measured against
> SAC 2026.15–2026.21 with the *new* story editor. Field notes, no customer-specific information.
> Prefer an API wherever one exists (`SAC_HEADLESS_ACCESS.md`); use the browser to **create the
> first example of a payload you then replay headless** (§9), to **render and look** (§10), and for
> the handful of admin screens with no API.

## 1. Tab hygiene — mistakes here are expensive

- **Address tabs by target id, never by URL substring.** A `--match story2` style filter takes the
  *first* substring hit. With two tabs open on the same tenant it clicked in a colleague's story that
  was being edited (harmless only because it was in view mode). List targets
  (`GET /json/list`), pick the exact 32–40 hex id, and warn when a substring matches several tabs.
- **Open your own tab** for every task: `PUT /json/new?<url-encoded>` (or `Target.createTarget`),
  close it with `GET /json/close/<id>` at the end. Never touch other tabs.
  `PUT /json/new` also **avoids the `beforeunload` dialog** that `Page.navigate` raises on an
  unsaved story tab and that CDP cannot dismiss.
- **A background tab is throttled.** `Page.captureScreenshot` hangs (or alternates 0.1 s and
  30 s), `Page.startScreencast` delivers no frames for tens of seconds, timings double. `visibilityState`
  still says `visible`. Call `GET /json/activate/<id>` / `Page.bringToFront` first; time ~30 probe
  captures and only record when all are < 0.2 s. For recordings use a `captureScreenshot` loop
  (~8 fps) rather than screencast.
- **Fix the viewport** (`Emulation.setDeviceMetricsOverride`, e.g. 1920×1080) before measuring or
  clicking by coordinates — otherwise the same story lays out differently from run to run.
- **Warm-up:** the first open after a story was written can show "story is being optimized" and
  load much slower. Test after a warm-up open.
- **While the renderer is busy it does not answer CDP.** During a client-side first import of
  millions of rows the tab neither evaluates nor screenshots. That is a busy renderer, not a crash.

## 2. Reading beats clicking: the UI5 model

SAC is UI5. Resource ids, names and data are in the **binding context**, not in DOM attributes
(a file row's DOM contains only generated ids), and synthetic clicks on rows often don't open them.

```js
const row = sap.ui.getCore().byId('<generated-row-id>');       // loop ...rows-row0..N to enumerate
const obj = row.getBindingContext().getObject();               // { name, resourceId, resourceType, … }
// open by URL:  #/story&/s/<resourceId>/?mode=view
```
**When a click won't fire, drop to the model, read the id, navigate by URL.** This single move
replaced most row-clicking.

- Admin pages can be inside a same-origin `<iframe>`: `document.querySelector('iframe').contentDocument`.
  Check for an iframe before concluding a selector "does not exist".
- Setting an input: use the control's `setValue` + `fireChange`, or the native value setter plus a
  dispatched `input`/`change` event. Plain `.value =` is ignored by the binding.
- `sap.m.MultiComboBox` etc.: `setSelectedItems` + `fireSelectionChange`.
- Don't try to parse the story cache in IndexedDB (`orca-store-*`): the record's `data` is an opaque
  binary blob, not gzip/deflate/JSON.
- Routes: `#/story&/s/<id>/?mode=view|edit|present`; embed: `…&shellMode=embed` (after `/story?`,
  joined with `&`); connections list is `#/connections` (plural). If a hash-only change is ignored,
  force a full navigation with a cache-buster query.

## 3. Trusted input vs synthetic events

`el.dispatchEvent(new MouseEvent('click'))` is **untrusted**. Anything that needs a user gesture —
opening a popup, copying to the clipboard, SSO hand-shakes — silently does not happen, and the
symptom often looks like a *server* error:

> "You have no access to Datasphere spaces." + toast "Connection to tenant … failed."

That was **not** a broken tenant link and **not** a permission problem: with a real click the same
list appears complete. ⚠️ Before believing a permission message in SAC, re-try with trusted input.

Use `Input.dispatchMouseEvent` (mousePressed/mouseReleased at coordinates), `Input.dispatchKeyEvent`
and `Input.insertText`. They also reach shadow-DOM content that no CSS selector can address.
Exceptions that *do* work with synthetic events: UI5 buttons via a dispatched
`pointerdown/mousedown/pointerup/mouseup/click` sequence, and — with a ~1 s render delay (don't
check immediately) — field selection in the BW query builder via `mousedown/mouseup/click ×2/dblclick`
on the table cell. Synthetic drag and drop never works.

Menus: open the file menu with a real click, confirm with a key event. `Ctrl+S` via CDP **saves only
if there is a real change** — "save without edits" is a no-op; use the menu to force it.
Some dropdown popups **close when the CDP socket is dropped** — open and select inside one script
run.

## 4. Shadow DOM

The new story editor renders panels and dialogs into shadow roots. `document.querySelector`,
`document.body.innerText` and selector-based click helpers find nothing, although the screenshot
shows the element. There are no iframes (`querySelectorAll('iframe').length === 0`) — the usual
explanation does not apply. Inject a recursive finder once:

```js
window.__deepAll = pred => { const out = [];
  (function walk(root, d) { if (d > 25 || !root) return;
    for (const el of root.querySelectorAll ? root.querySelectorAll('*') : []) {
      try { if (pred(el)) out.push(el); } catch (e) {}
      if (el.shadowRoot) walk(el.shadowRoot, d + 1); } })(document, 0);
  return out; };
window.__rects = text => window.__deepAll(el => el.children.length === 0 && el.textContent.trim() === text)
  .map(el => { const r = (el.closest('[role=button],button,li,tr,div') || el).getBoundingClientRect();
               return { x: Math.round(r.left + r.width/2), y: Math.round(r.top + r.height/2), w: r.width, h: r.height }; })
  .filter(r => r.w > 0 && r.h > 0);
```
- ⚠️ Always filter and slice: an unfiltered run returned 177 KB and blew the tool limit.
- The same text often appears several times (data panel *and* builder). Pick the right hit by x
  coordinate, and **re-read after every action** — the builder panel shifts, old coordinates miss.
- Widget ids in the DOM differ between the optimized renderer and the classic one; click tests need
  geometry, not ids.
- Read rendered values from shadow-DOM text and computed colours (that is how traffic lights were
  verified, `SAC_THRESHOLDS_TRAFFIC_LIGHTS.md` §7).

## 5. Drag and drop, grids, dialogs

- **Dimensions into a table:** prefer the *Add dimension* list (checkboxes; already-used fields are
  greyed; Esc closes). In the current table generation it works; an older note claiming only drag
  and drop worked was for the previous generation.
- **Drag and drop (when needed):** `mouseMoved` in ~20 steps, then **6 more `mouseMoved` on the
  target before releasing** — SAC arms the drop zone only after a few hover frames; without them the
  drop vanishes silently. The drop target is the section's `expandableDnDPanel` container, **not** the
  "add dimension" row, and the measure structure has its own nested zone (dropping a dimension there
  is lost silently). The measure structure hangs on exactly one axis; build the table with measures
  on the right axis from the start. Moving a chip can drag a set measure out with it; re-read the
  axes afterwards.
- **Handsontable grids** (the dimension editor): it is not a UI5 control. Click the cell
  (`.htCore tbody tr:nth-child(N) td:nth-child(M)`; column 1 is the row-number `TH`), then press **F2** —
  only then does the hidden `textarea.handsontableInput` accept key events. `Input.insertText` and
  setting `textarea.value` do not work (Handsontable reads its internal value on commit). Commit with
  Enter, then save with the toolbar.
- **Member picker in a filter dialog: the first checkbox is "select all".** A blind click on the first
  row selects every member; the filter then shows "(All)" and does nothing. Read checkboxes and labels
  together, un-tick select-all first, tick the wanted label, OK.
- **The format panel is long.** Number format (scaling, scale format, decimals, sign display) is
  several screen heights below the fold. Don't conclude "not available" before scrolling
  (`scrollIntoView` on the label found via the shadow walk). Scope follows the selection (data area vs
  header area vs whole table) — areas, not single rows.
- **Hiding empty rows/columns:** the "…" menu on the *section heading* in the builder (not on the chip)
  has zero- and null-suppression.
- **Tiles:** the "Model" tile in the modeller opens its dialog only when the inner `role=button`
  element (`sapMGT`) is clicked; label/wrapper clicks do nothing.
- **Do not trust a "can't do" you wrote down after a quick look.** Table features (threshold
  limited to column members, number scaling, empty-row suppression) were once declared impossible
  and all exist — `../datasphere-sac-field-guide/SAC_KNOWLEDGE.md` §12. Read the whole dialog before saying no.
  (In a story written through the API a member-limited threshold also needs the widget's
  `selectedDimensions` to match, `SAC_THRESHOLDS_TRAFFIC_LIGHTS.md` §2.)

## 6. The popup blocker, and re-connecting live connections

**Symptom:** toast "connection to tenant … failed", every chart says "invalid entity in the data
feed", F5 does not help, although SAC and Datasphere are signed in in the same Chrome.
**Cause:** after the Datasphere SAML session lapses, SAC re-establishes the live connection through
an SSO pop-up. Chrome's default "block pop-ups" stops it; the hand-shake runs into the void. The
table widget then simply issues no query: **no error in the network console**. ⚠️

One agent mis-diagnosed this as "a text-element annotation on a fact column breaks the query" and
rebuilt the model — wrongly. **Before any model hypothesis, check: does a freshly opened story load
data at all?**

**Fix without operator clicks (raw CDP):**
1. Open `chrome://settings/content/popups` in your own tab (browser-level target).
2. Through `Runtime.evaluate` search the settings shadow DOM and `.click()` the *third* `cr-button#addSite`
   (the "allowed to send pop-ups" list).
3. Focus `cr-input#site` and send `Input.insertText` with the SAC origin. Assigning the value in JS
   is not enough — the add button stays disabled.
4. Click the dialog's action button; verify the origin is listed; close the tab; reload the story tab.
   Data appears after ~40 s. The setting is profile-wide and persists.

Expect the identity-provider session to expire separately; if all tabs show its sign-in form, stop and
ask the operator. Don't try to automate someone's login.

## 7. Browser-based model builder pitfalls

- **"Create model → Start with data" from a BW query is a trap:** it creates two dimensions per
  characteristic (a text one and a key one), classifies numeric-looking keys (`00`, `10`, `500`) as
  *integer measures*, types amount/quantity as *integer* (decimals gone), and runs the first import
  **in the browser**: with millions of rows the tab freezes and no row arrives. Create an **empty
  model** with public dimensions first, then run a **server-side import job** with explicit column
  mapping (key display on, measures Decimal).
- **Never rebuild a Datasphere analytic model by delete + create.** The object id changes and
  every story on it loses its binding: the crosstab then renders only axis headers, no rows,
  **no error**. Change an existing model with `datasphere objects analytic-models update
  --technical-name <MODEL>` (without the flag `update` looks broken;
  `../datasphere-sac-field-guide/DSP_PROGRAMMATIC_ACCESS.md` §1.2). If a model was re-created anyway,
  redo the story bindings. ⚠️ Still finish the model before building the story.
- A crosstab with only one of several typed measure columns **drops rows silently** (rows that fill
  a different measure column — ratio, quantity — vanish and the variance columns show `0.00`). Put
  all measures that the model fills into the table.
- A story filtered to nothing queries the whole model (millions of virtual rows) and the table stays
  empty — same rule as "no heavy previews" in Datasphere.
- Sort order and indentation of a flat dimension come from the key (sort prefix + non-breaking
  spaces + label) because SAC sorts a flat dimension alphabetically. A text element on the key
  removes the prefix from the display, but **SAC caches model metadata**: a data refresh is not
  enough, **reload the page**.

## 8. Deleting objects through the UI

Some object types (data actions) have no API delete and no recycle bin, so this is **irreversible**.
Before you start: export or copy the definition as a verified backup, note the exact object identity
(name and generated id), check what depends on it (multi actions, schedules, stories), work on a
scratch object first, and get **explicit human confirmation** of the object to be deleted. Recipe that worked: avoid
the direct `#/dataaction&/da/…` route (the editor opens nameless and can hang); in a hung tab open a
fresh one, load `#/home`; left nav → *Data Actions* → breadcrumb folder → file list → row checkbox (read
its generated id from the row's UI5 id) → toolbar delete → **read the object name in the confirmation
dialog** before confirming → recompute row indices after each delete. A right-click context menu
cannot be driven with synthetic events. Stories can be moved to the recycle bin through
`contentlib stageDeleteList` (recoverable, but confirm the exact id list with a human first). A deleted *version* of a model needs the version-management dialog of a
planning-enabled story in view mode, with "only used versions" switched off.

## 9. Discovering write verbs by interception

When the UI can do something the API reference does not list, record what the UI sends:

1. In your own tab, install a `fetch` + `XMLHttpRequest` wrapper that appends
   `{url, method, body, status}` to `window.__cap`, **only for the endpoint you are studying**.
   Redact inside the browser, before anything is stored: drop `Authorization` and cookie headers,
   CSRF tokens and any field that is not part of the shape you need; keep response fields only
   if required, never whole bodies.
2. Perform the action once by hand (or by trusted input), on a scratch object.
3. Read the already-redacted `window.__cap` entry and keep the body as a template. The raw
   traffic never needs to reach the agent's output or logs.
4. Replay headless (`SAC_HEADLESS_ACCESS.md` §2). **One recorded call per verb was enough** for
   story creation, model and dimension creation, and data-action calls.

> ⚠️ **Unreleased internals, unsupported.** Recorded UI calls and the service registry below are
> internal interfaces: they may change or break with any release, carry no SAP support or
> compatibility promise, and may conflict with your licence/contract terms (check them). The
> supported alternative is the documented REST/OData and CLI surface; use interception only to
> learn a shape, and replay on a non-production tenant first.

The front end also contains a **service registry**: the main JS bundle carries a
`JSON.parse('{…}')` literal listing every REST path (hundreds) as `{packageId, objectName, serviceName,
method:[{name,verb}]}`, and a second list for the object-manager verbs. Extract it (find the
`JSON.parse` string, `unicode_escape`, `json.loads`) instead of guessing endpoint names. The generic
service proxy maps JS arguments positionally to `data:{p1,p2,…}` — that is why object-manager calls
look like `readObject {p1,p2,p3}`.

## 10. Rendering is part of the test

The server validates almost nothing it stores (`SAC_STORY_FORMAT.md` §9) — only a browser tells you
whether the story works. Always: open in **view mode**, in **your own tab**, at a fixed viewport;
read text and colours from the DOM (shadow walk) and take a screenshot; run clicks with trusted input.
Test **both** entry paths — direct URL in a fresh tab *and* via the app shell (`#/home` first, then
set `location.hash` to the story) — they use different renderers (`SAC_STORY_FORMAT.md` §10, "shell trap").
Details of the loops in `VERIFICATION_LOOPS.md`.

## 11. Reading documentation the bot-blockers hide

The SAP Help portal is a client-rendered SPA, the community site answers 403 to non-browser agents,
and some support-note pages sit behind bot protection. A plain fetch returns an empty shell. A real
browser tab does not:

- Open a **new tab in a browser that has no tenant login** (never mix with your tenant session),
  navigate, then poll `document.body.innerText` until it exceeds ~1500 characters (8–10 s); reading
  one second after `Page.navigate` returns only the table of contents. One page at a time, close each
  tab, at most two concurrent sessions.
- Help URLs: the `loio` resolves independently of the deliverable name; add `?locale=en-US` or you get
  the German text; the page text contains the whole table of contents, so cut to the part after the
  heading. The page head names the version.
- Public support notes are readable without login (status "Public"); non-public ones answer 404 —
  that is the boundary, don't go around it.
- Links through `…/http.svc/login?…` are login redirects — don't follow.
- The "what's new" viewer shows only the upcoming quarter by default; the previous quarter's list
  is in the corresponding support note.
- ⚠️ **A negative search result is not proof of non-existence.** An option that exists
  ("define unassigned members manually" in validation rules, `../datasphere-sac-field-guide/SAC_KNOWLEDGE.md` §12) was struck
  from a draft twice because a search found nothing. Removing a claim needs the same evidence as
  asserting it: the rendered page plus a grep for the phrase.
