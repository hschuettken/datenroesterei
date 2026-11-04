# SAC — Getting a Non-Interactive Session

> Companion to `../datasphere-sac-field-guide/SAC_APIS.md` (the four access planes, OAuth client
> creation, the internal FPA layer; the API-level facts for the OAuth route are in its §1.1 and
> §1.2). This file is the *operating* side: how an unattended process obtains and keeps a
> session on the planes that need a **user**, and what to do about technical identities. Field
> notes, no customer-specific information.

## 1. The decision in one table

| You need | Identity that works | Browser needed? |
|---|---|---|
| Read/write stories, models, data actions via the FPA layer | **user context** — authorization-code token (§2) or harvested browser cookies (§4) | once per refresh-token lifetime (§2) / per session (§4) |
| Public REST API reads (stories list, SCIM, export) | client-credentials **or** authorization-code token — with *opposite* header behaviour (§3, `../datasphere-sac-field-guide/SAC_APIS.md` §2) | no |
| Data Export Service (read model facts) | client-credentials, scope-only | no |
| Start a multi action | a **user** with rights on the object | no, once the refresh token exists |
| Render a story against a live Datasphere model | a real browser session with a valid IdP session | yes, always (§7) |

The recurring trap: *"it works with my browser cookies"* is not evidence that a token-based
identity will work. The FPA layer ignores client-credentials tokens entirely (HTTP 200 with an
HTML login stub), and the object-level ACL check on multi actions only has meaning for a
principal that is a user.

## 2. OAuth authorization-code with a refresh token — the browser-free route

The FPA layer is often described as "cookie-only". It is not: a user-context
authorization-code token works, and its refresh token removes the browser from the request path.
**[observed]** API-level facts (grant, scopes, token lifetimes, placeholder secret, bearer-to-session
handshake): `../datasphere-sac-field-guide/SAC_APIS.md` §1.1. The recipe:

1. **Create the client** (Administration → App Integration): purpose *Interactive Usage*, grant
   *Authorization Code*, a redirect URI that nothing listens on (an unused local port, e.g. `http://localhost:8080` as a placeholder — you only need to read the `?code=` off the address bar; the code is single-use, so redeem it right away and do not run a listener on that port). Observed: a plain authorization-code client without PKCE worked here. Refresh-token lifetime is set
   in the same dialog (default 720 h; a longer value, up to a documented maximum, is possible —
   the lifetime is what decides how often a human has to be involved).
2. **Fetch the code once:** open
   `<authorize_endpoint>?response_type=code&client_id=<id>&redirect_uri=<redirect_uri>` in a
   *fresh* browser tab that is already logged in; the tab ends on
   `http://localhost:8080/?code=<code>`. Read the code from the tab URL.
3. **Exchange:** `POST <token_endpoint>` with HTTP Basic (client id/secret),
   `grant_type=authorization_code`, `code=<code>`, the same `redirect_uri` → access token
   (~1 h) **plus a `refresh_token`**.

   *If your client does require PKCE* (it varies per client; see
   `../datasphere-sac-field-guide/DSP_PROGRAMMATIC_ACCESS.md` §1.1), use a matching pair — the
   verifier is generated once, kept, and sent only at the exchange:
   ```
   code_verifier  = <random 43–128 chars, A-Z a-z 0-9 - . _ ~>
   code_challenge = BASE64URL(SHA256(code_verifier))        # no padding
   authorize: ...?response_type=code&client_id=<id>&redirect_uri=<redirect_uri>
                  &code_challenge=<code_challenge>&code_challenge_method=S256
   token:     grant_type=authorization_code&code=<code>&redirect_uri=<redirect_uri>
                  &code_verifier=<code_verifier>
   ```
4. **Refresh:** `grant_type=refresh_token` → new access token. The refresh token was **not rotated**
   on refresh in our observation, so one stored refresh token serves until it expires or is
   revoked.
5. **Turn the bearer token into a session — do not use it as a bare header** (`../datasphere-sac-field-guide/SAC_APIS.md` §1.1).
   ```
   GET /sap/fpa/services/rest/epm/contentlib      Authorization: Bearer <token>   x-csrf-token: fetch
     → 500 "Function doGet has not been implemented"   (expected; the useful part is the response)
     ← Set-Cookie: JSESSIONID, __VCAP_ID__, __VCAP_ID_META__   + header x-csrf-token: <32–44 chars>
   ```
   Every following `POST {action,data}` must reuse the **same HTTP session** (cookies +
   `Authorization` + that CSRF token). ⚠️ A POST carrying only the bearer header, without the
   cookies, returns **403 with a small HTML body** — it looks like a permission problem and is a
   session problem.
6. **Public API with this token:** works, but see §3 for the header trap.

Consequence: the harvested-cookie route (§4) drops to a fallback; the tab is needed once per
refresh-token lifetime.

### Two traps while creating the client

- ⚠️ **The secret you can see is a placeholder** (`../datasphere-sac-field-guide/SAC_APIS.md` §1.1). The real secret is
  reachable only through the **"copy key"** button of the creation-result dialog. Automation
  capture: hook `navigator.clipboard.writeText` (and `document.execCommand('copy')`) *before* a
  **real click** (CDP `Input.dispatchMouseEvent`, see `SAC_BROWSER_AUTOMATION.md` §3) on that
  button. A client created with a wrongly captured secret is an unusable leftover — it cannot be
  edited into working; create a new one. (Secrets cannot be rotated anyway, `../datasphere-sac-field-guide/SAC_APIS.md` §1.)
- **Tabs and tiles need real clicks.** The *App Integration* tab in Administration ignores
  `element.click()`; use a trusted mouse event. Name and redirect URI are the only mandatory
  fields for the interactive purpose; set them through the UI5 control (`setValue` +
  `fireChange`), not by assigning `.value`.

## 3. Public API: the two tokens behave in opposite ways

On the same tenant the public API (`/api/v1/…`) wants the header `x-sap-sac-custom-auth: true`
for a client-credentials token and **rejects** it for an authorization-code token (*field observation, re-test on your tenant*); the two
tokens also live in separate CSRF worlds. The table and the stories-list caveat are in
`../datasphere-sac-field-guide/SAC_APIS.md` §2 ("Further observations"). Operating consequences:

- A client that "works with the header" in one setup breaks in the other, and the failure for
  the client-credentials case is a `200`. Check the body is JSON, never the status code alone.
- Keep one HTTP session object per token type; do not share CSRF tokens between `/api/v1` and
  the FPA layer.

## 4. Fallback: harvest the session from a logged-in browser

When no authorization-code client exists (e.g. a locked-down tenant where creating one is not
allowed), take the cookies from a tab the operator is already logged into. **[observed]**

1. Open a raw WebSocket to a *page* target of the remote-debugging port (host-match the tenant;
   never touch other tabs) and call `Network.getAllCookies`; filter by cookie domain. Do **not**
   use `Network.getCookies {urls}` — it drops path-scoped cookies. The session on the tenants tested was
   `JSESSIONID` + `__VCAP_ID__` + `__VCAP_ID_META__`, all HttpOnly (so JavaScript in the page could
   never have given them to you).
2. Store the jar with mode `600`.
3. Fetch the CSRF token as in §2, step 5 and POST to the **bare service URL**. (On some tenants a
   `?tenant=<guid>` parameter is mandatory, see `../datasphere-sac-field-guide/SAC_APIS.md` §6; on others it is not needed.)
4. **A dead session is `200 text/html`** (a login stub; `../datasphere-sac-field-guide/SAC_APIS.md` §6). Always check the body
   parses as JSON; raise a dedicated `SessionExpired`.
5. Session idle timeout is ~3600 s by default. Continuous traffic kept it alive over a 30-minute
   bulk pull; for longer gaps send a cheap keep-alive call or re-harvest.

Client-side gotchas that cost hours:

- **IPv6/DNS64.** A host with a DNS64 resolver whose synthesised AAAA records are black-holed makes
  Python `requests` hang one connect-timeout per address while `curl` works. Force IPv4 in the
  client.
- **Nameless cookies** (`name=""`, path-scoped junk the page sets) must **not** be replayed — the
  approuter answers `500 Internal Server Error` (text/plain). Skip them when loading the jar.
- **CSRF token length differs per tenant** (32 vs 44 characters). Never validate its length.
- `getResourceEx {resourceId}` returns only `{resourceId, objectId, spaceId}`; the `objectId`
  (`TYPE:<pkg>:<id>`) carries the package. Take it from there, never hard-code it.

## 5. Enumerating what exists (reads)

All `POST /sap/fpa/services/rest/epm/<service>` with `{action, data}`:

| Goal | Call |
|---|---|
| Everything visible | `contentlib searchAllResources {searchCriteria:{value:""}}` — empty `value` lists all; `%` and `*` are **not** wildcards |
| Typed, server-side | add `resourceTypes:"PLANNINGSEQUENCE;MULTIACTIONS"` inside `searchCriteria` — **one string, `;`-separated**. ⚠️ A comma list is silently ignored (you get everything); an array is rejected with `INVALID_INPUT` |
| Metadata in bulk | `contentlib getResources {resourceIds:[≤200]}` — a batch containing a system folder (public / users / input-schedule roots) answers `ILLEGAL_OPERATION`; bisect to find it |
| Folder walk | `contentlib getSubNodes {resourceId:"ROOT"|<folder>}` (one call per folder) |
| Object-manager listing | `objectmgr listObjects {p1:"<TYPE>",p2:true,p3:{isLocal:false},p4:false}` — exists, but returns **fewer** objects than the search (only objects with a direct right). Use the search for an inventory |

Unknown *top-level* keys in `searchCriteria`'s envelope are rejected (`Invalid input parameter`),
unknown *inner* keys are silently ignored. A folder has no `objectId`, and `getContent` on a folder
is `500 ILLEGAL_OPERATION`.

Bulk pulls: 1 request/s, sequential, resumable, stratified sampling when you only need a
representative corpus. Budget the time: a bulk pull of many stories runs for a long time at that rate.
`readObject` and `getContent` return the same payload (+~2 KB resource metadata for
`getContent`) — one of them is enough.

## 6. Technical identities: what to do instead

Question: *can an unattended application use a technical SAC identity instead of one person's
token?* Short answer, **[observed]**: no, not for anything that needs a user. The facts
(a client-credentials token has no user, cannot be given rights, cannot start a multi action;
SAML-bearer needs a tenant-wide trust change; a central-identity "technical user" is half an
identity and costs a licence) are in `../datasphere-sac-field-guide/SAC_APIS.md` §1.2. The operating consequences:

- **Reads of model data:** use a **dedicated read client with only the "Data Export Service"
  access** (`../datasphere-sac-field-guide/SAC_APIS.md` §2) rather than reusing a broad API client. It needs no object rights.
- **Anything with an ACL** (multi action start, story write, data-action execution): use the
  authorization-code + refresh-token route (§2). A non-existent id answers `404`, "no right"
  answers `403` — that is how you tell the two apart.
- **Audit:** every run is attributed to the token owner. Keep the approval actor in your own
  application log instead of basing a four-eyes control on the SAC user id.
- Plan a real mailbox/alias and one planning licence for any dedicated human-shaped identity
  that must own the refresh token.

## 7. Browser sessions you cannot replace

- **Bearer cookies open the story view but not live Datasphere data.** Setting the SAC session
  cookies into a tab (`Network.setCookie`) opens a story, but live-connection widgets are refused
  ("connection to tenant … failed"): the live connection needs the browser's **SAML session**,
  which is a separate session at the identity provider and expires separately. When every tab
  shows the IdP sign-in form, only a human can continue.
- **Datasphere analytic queries (InA) from a SAC tab do work** with `fetch(url, {credentials:'include'})`
  against the Datasphere host, using the Datasphere bearer cookies — useful for fetching metadata
  and numbers without rendering anything (`VERIFICATION_LOOPS.md` §3).
- **The popup blocker is part of the login.** See `SAC_BROWSER_AUTOMATION.md` §6 — it produces
  the same error as an expired session.

## 8. Client library guard rails worth copying

A small client (≈1000 lines: cookie jar, CSRF handling, `call(service, action, data)`, planning
helpers, a CLI) is enough. The guard rails that mattered:

- **Writes are opt-in per object and per process.** A constructor flag `allow_write` and a CLI flag
  `--allow-write`; every write verb (`updateContent`, `updateObject`, `createObjectOfType`,
  `createFolder`, running a multi action, `callFunction` for anything that executes) raises unless
  both are set. `callFunction` is a *generic* verb — classify the function name, not the verb.
- **Name-prefix fence.** Creation commands refuse names that do not start with a scratch prefix
  (`<scratch-prefix>_…`) unless an explicit override flag is given. Copy first, experiment on the copy.
- **Rate limit.** A `min_interval` between calls (0.2–1 s). Export-style endpoints take ~1 s per
  call regardless.
- **One session object.** Reuse it for CSRF + cookies + bearer (§2, step 5). Refresh CSRF once on `403`.
- **Redact on the way out.** Never print tokens or the cookie jar; story JSON can contain
  credentials too (`SAC_STORY_FORMAT.md` §1).
- **Always back up before a write:** `getContent` → file, then write, then read back and diff.
