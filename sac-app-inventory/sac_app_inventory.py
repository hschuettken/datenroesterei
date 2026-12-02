#!/usr/bin/env python3
"""sac_app_inventory.py - inventory and document one SAP Analytics Cloud application.

Reads a tenant read-only, drills into one application (a set of stories, models, data actions and
multi actions), and writes an HTML report plus machine-readable fact files that an AI assistant can
turn into technical documentation, a user guide, training material or test scenarios.

  * Standalone: Python 3.9+, standard library only, no pip install.
  * Deterministic: no AI inside. Same tenant state -> same output.
  * Read-only: GET on an allowlist of published REST paths. There is no code path for PUT/PATCH/DELETE.

!!! --internal on uses INTERNAL, UNDOCUMENTED SAP endpoints (story, data action and multi action
!!! definitions). They are not part of the published API, can change or break with any release and
!!! may conflict with your SAP contract. Use only on test/showcase tenants and only with approval.
!!! Provided AS IS, without warranty of any kind. See README.md.

Quick start:
  python sac_app_inventory.py --selftest
  python sac_app_inventory.py --demo --out out_demo                      # no tenant needed
  python sac_app_inventory.py --prefix DEMO_ --out out_public            # published APIs only
  python sac_app_inventory.py --prefix DEMO_ --login --internal on --accept-internal-risk --out out_internal
  python sac_app_inventory.py --rebuild out_internal                     # re-render, no tenant calls
  python sac_app_inventory.py --rebuild out_new --diff out_old           # what changed

Settings: command line > environment > config file (sac_app_inventory.ini, see --write-config).
Secrets only via environment variables or an env file (sac_app_inventory.env), never in the INI file
and never on the command line. See HOWTO.md.
"""
from __future__ import annotations

import argparse
import base64
import configparser
import csv
import datetime as dt
import hashlib
import html
import http.server
import io
import json
import os
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from collections import Counter, OrderedDict
from pathlib import Path

VERSION = "0.2.0"
SCHEMA = 2
SCRIPT_DIR = Path(__file__).resolve().parent

try:  # Windows consoles: never crash on a non-ASCII story name
    sys.stdout.reconfigure(errors="replace")  # type: ignore[attr-defined]
except Exception:
    pass

# Prefer IPv4: a broken IPv6 route can make the connect hang. Harmless elsewhere.
_orig_gai = socket.getaddrinfo


def _gai_v4_first(*args, **kw):
    return sorted(_orig_gai(*args, **kw), key=lambda r: 0 if r[0] == socket.AF_INET else 1)


socket.getaddrinfo = _gai_v4_first
socket.setdefaulttimeout(60)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow redirects: a redirect could carry the bearer token or client secret to another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)

INTERNAL_WARNING = (
    "INTERNAL MODE: reads story, data action and multi action definitions over undocumented SAP endpoints. "
    "Not part of the published API, unsupported, may break with any release and may conflict with your "
    "SAP contract. Test/showcase tenants only, with approval. No warranty."
)

# ============================================================================================ allowlist
PUBLIC_GET = [  # (regex on path+query, published API area)
    (r"^/api/v1/stories(\?include=models)?$", "Content: stories"),
    (r"^/api/v1/\$metadata$", "Content: $metadata"),
    (r"^/api/v1/Resources(\('[A-Za-z0-9]+'\)/(resourceModels|storyPages|isValid|resourceQueryValidationStatusInfos|"
     r"resourcePermissions))?\?[^#/]*$", "Content: Resources"),
    (r"^/api/v1/Repositories(\?[^#/]*)?$", "Content: Repositories"),
    (r"^/api/v1/filerepository/(\$metadata|Resources)(\?[^#/]*)?$", "Content: filerepository"),
    (r"^/api/v1/dataimport/models(/[A-Za-z0-9]+(/metadata)?)?$", "Data import: models"),
    (r"^/api/v1/dataexport/administration/Namespaces\('sac'\)/Providers(\?[^#/]*)?$", "Data export: providers"),
    (r"^/api/v1/dataexport/providers/sac/[A-Za-z0-9]+/\$metadata$", "Data export: provider $metadata"),
    (r"^/api/v1/scim/(Users|Groups)(\?[^#/]*)?$", "Users and teams: SCIM"),
]
INTERNAL_POST = {"contentlib": {"getContent"}, "objectmgr": {"readObject"}}  # read verbs only
INTERNAL_CSRF_GET = "/sap/fpa/services/rest/epm/contentlib"
RX_OBJ_ID = re.compile(r"(PLANNINGSEQUENCE|MULTIACTIONS):[\w.]+:[0-9A-Za-z]{16,40}")
RX_SAFE_ID = re.compile(r"^[A-Za-z0-9]+$")
RX_HOST = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:[0-9]{1,5})?$")
ENV_ALLOWED = {"SAC_HOST", "SAC_TOKEN_URL", "SAC_AUTHORIZE_URL", "SAC_CLIENT_ID", "SAC_CLIENT_SECRET",
               "SAC_USER_CLIENT_ID", "SAC_USER_CLIENT_SECRET", "SAC_USER_REFRESH_TOKEN", "SAC_USER_TOKEN"}
FORMATS = {"html", "json", "pack", "techdoc", "mermaid", "csv"}


class PolicyViolation(Exception):
    pass


# ============================================================================================ settings
DEFAULTS = OrderedDict([
    # tenant
    ("host", ""), ("token_url", ""), ("authorize_url", ""),
    # selection
    ("prefix", ""), ("regex", ""), ("exclude", ""), ("folder", ""), ("stories", ""), ("follow_references", True),
    # run
    ("internal", "off"), ("user_token", "auto"), ("login", False),
    ("port", 8080), ("min_interval", 0.5), ("max_pages", 100), ("full_filerepo", False),
    # output
    ("out", "sac_app_inventory_out"), ("title", ""), ("keep_raw", True), ("show_people", False),
    ("mask_tenant", False), ("include_code", True),
    ("formats", "html,json,pack,techdoc,mermaid,csv"),
])
SECTIONS = {
    "tenant": ["host", "token_url", "authorize_url"],
    "selection": ["prefix", "regex", "exclude", "folder", "stories", "follow_references"],
    "run": ["internal", "user_token", "login", "port", "min_interval", "max_pages",
            "full_filerepo"],
    "output": ["out", "title", "keep_raw", "show_people", "mask_tenant", "include_code", "formats"],
}
ENV_MAP = {"host": "SAC_HOST", "token_url": "SAC_TOKEN_URL", "authorize_url": "SAC_AUTHORIZE_URL"}
SECRET_ENV = ["SAC_CLIENT_ID", "SAC_CLIENT_SECRET", "SAC_USER_CLIENT_ID", "SAC_USER_CLIENT_SECRET",
              "SAC_USER_REFRESH_TOKEN", "SAC_USER_TOKEN"]

CONFIG_TEMPLATE = """\
; sac_app_inventory.ini - settings (NO secrets here; secrets go into environment variables or the env file)
; Precedence: command line > environment > this file. Delete a line to use the default.

[tenant]
; host without https://, e.g. <tenant>.<region>.hcs.cloud.sap
host =
; OAuth token endpoint of the tenant, e.g. https://<tenant>.authentication.<region>.hana.ondemand.com/oauth/token
token_url =
; optional; default: token_url with /oauth/token replaced by /oauth/authorize
authorize_url =

[selection]
; how to find the application: any combination of prefix / regex / folder / stories
; name prefix of all objects of the application (stories, data actions, multi actions, models)
prefix =
; alternative to prefix: regular expression on the object name
regex =
; leave out objects whose name matches this regex, e.g. TMP|TEST|COPY
exclude =
; only stories whose folder path contains this text (case-insensitive)
folder =
; explicit story names or IDs, comma-separated (added to the selection)
stories =
; internal mode: also read data actions / multi actions referenced by the stories even if their name does not match
follow_references = yes

[run]
; off = published APIs only (policy compliant) | on = also internal, unsupported endpoints
; internal = on additionally needs --accept-internal-risk on the command line, for every single run
internal = off
; auto = use a user token when one is available | off = technical token only
user_token = auto
; yes = open the browser for an interactive login (authorization code flow)
login = no
; local redirect port for login; must match the redirect URI of the OAuth client (http://localhost:<port>)
port = 8080
; seconds between two calls (be gentle with the tenant)
min_interval = 0.5
max_pages = 100
; list the whole file repository for the tenant statistics (slow on big tenants)
full_filerepo = no

[output]
out = sac_app_inventory_out
; report title; default: derived from the selection
title =
; keep raw responses in <out>/raw (needed for the hash manifest)
keep_raw = yes
; show user IDs (created by / changed by). Default no: documentation should not carry personal names
show_people = no
; replace the tenant host by <tenant> in all outputs (for sharing reports)
mask_tenant = no
; include script code in report.html and facts.json
include_code = yes
; html, json, pack (userdoc_pack.md), techdoc (techdoc_skeleton.md), mermaid (graph.mmd), csv (objects.csv)
formats = html,json,pack,techdoc,mermaid,csv

[publish]
; read by sac_publish.py (PDF / PowerPoint from the Markdown the AI agent writes)
; accent colour for rules, numbers and title band - use your corporate colour
accent = #1f5f8b
; font: CSS font stack for PDF, first name is used in PowerPoint (empty = Segoe UI / Helvetica / Arial)
font =
; logo image for cover page and title slide (PNG/SVG/JPG)
logo =
; footer label on every page, e.g. Internal or Confidential - for training only
label =
; source tags [F] [I] ...: subtle (small grey), show, hide (customer copy; slides always move them to the notes)
tags = subtle
; A4 or Letter
paper = A4
; corporate PowerPoint (.pptx) whose masters and layouts are used; empty = built-in clean layout
pptx_template =
; path to msedge / chrome / chromium if not found automatically
browser =
"""


def _as_bool(v) -> bool:
    return v if isinstance(v, bool) else str(v).strip().lower() in ("1", "yes", "true", "on", "y")


def _coerce(key: str, v):
    d = DEFAULTS[key]
    if isinstance(d, bool):
        return _as_bool(v)
    if isinstance(d, int):
        return int(v)
    if isinstance(d, float):
        return float(v)
    return "" if v is None else str(v).strip()


def load_env_file(path: str | None) -> str | None:
    """KEY=VALUE lines. Variables already set in the environment win. Values are never printed."""
    p = Path(path) if path else SCRIPT_DIR / "sac_app_inventory.env"
    if not p.is_file():
        if path:
            raise SystemExit(f"env file not found: {p}")
        return None
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        if k not in ENV_ALLOWED:
            raise SystemExit(f"{p.name}: unsupported key '{k}' (allowed: {', '.join(sorted(ENV_ALLOWED))})")
        os.environ.setdefault(k, v.strip().strip('"').strip("'"))
    return str(p.name)


def load_settings(a: argparse.Namespace) -> dict:
    s = dict(DEFAULTS)
    cfg_path = Path(a.config) if a.config else SCRIPT_DIR / "sac_app_inventory.ini"
    if a.config and not cfg_path.is_file():
        raise SystemExit(f"config file not found: {cfg_path}")
    s["_config"] = None
    if cfg_path.is_file():
        cp = configparser.ConfigParser(inline_comment_prefixes=(";", "#"), interpolation=None)
        cp.read(cfg_path, encoding="utf-8")
        for sec, keys in SECTIONS.items():
            for k in keys:
                if cp.has_option(sec, k) and cp.get(sec, k).strip() != "":
                    s[k] = _coerce(k, cp.get(sec, k))
        known = {k for keys in SECTIONS.values() for k in keys}
        for sec in cp.sections():
            if sec == "publish":  # read by sac_publish.py
                continue
            for k in cp.options(sec):
                if k not in known:
                    hint = (" - credentials belong into the environment or the env file, never into the INI"
                            if re.search(r"secret|token|password|client", k, re.I) else "")
                    raise SystemExit(f"{cfg_path.name} [{sec}]: unknown key '{k}'{hint}")
        s["_config"] = cfg_path.name
    for k, env in ENV_MAP.items():
        if os.environ.get(env):
            s[k] = os.environ[env].strip()
    for k in DEFAULTS:
        v = getattr(a, k, None)
        if v is not None:
            s[k] = _coerce(k, v)
    s["host"] = s["host"].replace("https://", "").strip().strip("/")
    if s["host"] and not RX_HOST.match(s["host"]):
        raise SystemExit("host must be a bare host name like <tenant>.<region>.hcs.cloud.sap (no path, no query)")
    for k in ("token_url", "authorize_url"):
        if s[k] and not re.match(r"^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?/[^?#\s]*$", s[k]):
            raise SystemExit(f"{k} must be an https:// URL without query string")
    if s["internal"] not in ("off", "on"):
        raise SystemExit("internal must be 'off' or 'on'")
    if s["user_token"] not in ("auto", "off"):
        raise SystemExit("user_token must be 'auto' or 'off'")
    s["formats"] = {x.strip() for x in s["formats"].split(",") if x.strip()}
    bad = s["formats"] - FORMATS
    if bad:
        raise SystemExit(f"unknown format(s): {', '.join(sorted(bad))} (allowed: {', '.join(sorted(FORMATS))})")
    s["accept_internal_risk"] = bool(getattr(a, "accept_internal_risk", None))
    return s


# ============================================================================================ http
class Client:
    """Every call goes through the allowlist. There are deliberately no PUT/PATCH/DELETE methods."""

    def __init__(self, host: str, min_interval: float, internal: bool):
        self.base = "https://" + host
        self.min_interval, self.internal = min_interval, internal
        self._last = 0.0
        self.log: list = []
        self.cookies: dict = {}
        self.csrf = None

    def _wait(self):
        d = self.min_interval - (time.time() - self._last)
        if d > 0:
            time.sleep(d)
        self._last = time.time()

    def _check_get(self, path: str) -> str:
        if path == INTERNAL_CSRF_GET:
            if not self.internal:
                raise PolicyViolation("internal endpoint blocked (internal mode is off)")
            return "INTERNAL: CSRF fetch"
        for rx, api in PUBLIC_GET:
            if re.match(rx, path):
                return api
        raise PolicyViolation(f"path not in allowlist: {path}")

    def _send(self, req: urllib.request.Request, use_cookies: bool = False):
        if use_cookies and self.cookies:
            req.add_header("Cookie", "; ".join(f"{k}={v}" for k, v in self.cookies.items()))
        try:
            r = _OPENER.open(req, timeout=180)
            code, body, hdr = r.status, r.read(), r.headers
        except urllib.error.HTTPError as ex:
            code, body, hdr = ex.code, ex.read(), ex.headers
        for c in (hdr.get_all("Set-Cookie") or []) if use_cookies else []:
            k, _, v = c.split(";", 1)[0].partition("=")
            if k:
                self.cookies[k.strip()] = v.strip()
        return code, body, hdr

    def get(self, path: str, token: str, *, custom_auth: bool, accept: str = "application/json",
            label: str = ""):
        api = self._check_get(path)
        self._wait()
        req = urllib.request.Request(self.base + path, method="GET")
        req.add_header("Authorization", "Bearer " + token)
        req.add_header("Accept", accept)
        if custom_auth:
            req.add_header("x-sap-sac-custom-auth", "true")
        if path == INTERNAL_CSRF_GET:
            req.add_header("x-csrf-token", "fetch")
        t0 = time.time()
        code, body, hdr = self._send(req, use_cookies=(path == INTERNAL_CSRF_GET))
        if path == INTERNAL_CSRF_GET:
            self.csrf = hdr.get("x-csrf-token")
        self.log.append({"ts": now(), "method": "GET", "path": path, "api": api, "token": label,
                         "status": code, "bytes": len(body), "ms": int((time.time() - t0) * 1000)})
        return code, body

    def internal_post(self, service: str, action: str, data, token: str):
        if not self.internal:
            raise PolicyViolation("internal endpoint blocked (internal mode is off)")
        if action not in INTERNAL_POST.get(service, set()):
            raise PolicyViolation(f"internal action not allowed: {service}.{action}")
        if not self.csrf:
            self.get(INTERNAL_CSRF_GET, token, custom_auth=False, label="user")
        self._wait()
        path = f"/sap/fpa/services/rest/epm/{service}"
        req = urllib.request.Request(self.base + path, method="POST",
                                     data=json.dumps({"action": action, "data": data}).encode())
        for k, v in {"Authorization": "Bearer " + token, "Content-Type": "application/json",
                     "Accept": "application/json", "x-csrf-token": self.csrf or ""}.items():
            req.add_header(k, v)
        t0 = time.time()
        code, body, _ = self._send(req, use_cookies=True)
        self.log.append({"ts": now(), "method": "POST", "path": f"{path} [{action}]",
                         "api": "INTERNAL read (unsupported)", "token": "user", "status": code,
                         "bytes": len(body), "ms": int((time.time() - t0) * 1000)})
        return code, body


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


# ============================================================================================ tokens
def _token_request(url: str, cid: str, sec: str, data: dict) -> dict:
    req = urllib.request.Request(url, method="POST", data=urllib.parse.urlencode(data).encode())
    req.add_header("Authorization", "Basic " + base64.b64encode(f"{cid}:{sec}".encode()).decode())
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        with _OPENER.open(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as ex:
        raise SystemExit(f"token request failed: HTTP {ex.code} (grant type {data.get('grant_type')})")


def technical_token(s: dict):
    cid, sec = os.environ.get("SAC_CLIENT_ID"), os.environ.get("SAC_CLIENT_SECRET")
    if not (s["token_url"] and cid and sec):
        return None
    return _token_request(s["token_url"], cid, sec, {"grant_type": "client_credentials"})["access_token"]


def user_token(s: dict):
    if s["user_token"] == "off":
        return None
    if os.environ.get("SAC_USER_TOKEN"):
        return os.environ["SAC_USER_TOKEN"]
    url = s["token_url"]
    cid, sec = os.environ.get("SAC_USER_CLIENT_ID"), os.environ.get("SAC_USER_CLIENT_SECRET")
    if not (url and cid and sec):
        return None
    if os.environ.get("SAC_USER_REFRESH_TOKEN") and not s["login"]:
        return _token_request(url, cid, sec, {"grant_type": "refresh_token",
                                              "refresh_token": os.environ["SAC_USER_REFRESH_TOKEN"]})["access_token"]
    if not s["login"]:
        return None
    port = s["port"]
    redirect = f"http://localhost:{port}"
    box: dict = {}
    state = base64.urlsafe_b64encode(os.urandom(18)).decode().rstrip("=")

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            u = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(u.query)
            if u.path in ("", "/") and "code" in q and (q.get("state") or [None])[0] == state:
                box["code"] = q["code"][0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"<h3>Login received. You can close this window; the script continues.</h3>")

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", port), H)
    srv.timeout = 1

    def serve():
        t_end = time.time() + 300
        while "code" not in box and time.time() < t_end:
            srv.handle_request()

    th = threading.Thread(target=serve, daemon=True)
    th.start()
    auth = s["authorize_url"] or url.replace("/oauth/token", "/oauth/authorize")
    full = (f"{auth}?response_type=code&client_id={urllib.parse.quote(cid, safe='')}"
            f"&redirect_uri={urllib.parse.quote(redirect, safe='')}&state={state}")
    print(f"[login] browser opens for the SAC login (redirect {redirect}); waiting up to 5 minutes ...")
    webbrowser.open(full)
    th.join(310)
    srv.server_close()
    if not box.get("code"):
        raise SystemExit("no authorization code received within 5 minutes")
    return _token_request(url, cid, sec, {"grant_type": "authorization_code", "code": box["code"],
                                          "redirect_uri": redirect})["access_token"]


# ============================================================================================ helpers
def jload(b):
    try:
        return json.loads(b)
    except Exception:
        return None


def odata_results(d) -> list:
    if not isinstance(d, dict):
        return []
    if "d" in d:
        x = d["d"]
        return x.get("results", []) if isinstance(x, dict) else (x or [])
    return d.get("value", [])


def odate(v):
    m = re.search(r"/Date\((\d+)", str(v or ""))
    if m:
        return dt.datetime.fromtimestamp(int(m.group(1)) / 1000, dt.timezone.utc).strftime("%Y-%m-%d %H:%M")
    return str(v)[:16].replace("T", " ") if v else None


def short_hash(text) -> str:
    return hashlib.sha1((text or "").encode("utf-8")).hexdigest()[:10]


def parse_des_metadata(xml: str) -> dict:
    """Data export service $metadata (OData v4 EDMX) -> measures, dimensions with attributes, hierarchy sets."""
    out = {"measures": [], "dimensions": [], "hierarchySets": []}
    m = re.search(r'<EntityType Name="FactData">(.*?)</EntityType>', xml, re.S)
    if m:
        for name, typ in re.findall(r'<Property Name="([^"]+)" Type="([^"]+)"', m.group(1)):
            (out["measures"] if typ in ("Edm.Decimal", "Edm.Double", "Edm.Int32", "Edm.Int64")
             else out["dimensions"]).append({"name": name, "type": typ})
    for d in out["dimensions"]:
        m = re.search(rf'<EntityType Name="{re.escape(d["name"])}Master">(.*?)</EntityType>', xml, re.S)
        if m:
            d["attributes"] = [p for p in re.findall(r'<Property Name="([^"]+)"', m.group(1))
                               if p not in ("ID", "Description")]
    out["hierarchySets"] = re.findall(r'<EntitySet Name="([^"]+)MasterWithHierarchy"', xml)
    return out


# ============================================================================================ story parser
def instance_key(inst: str) -> str:
    """Instance IDs look like [{"story":"..."},{"button":"<uuid>"}]; the object itself is the LAST element."""
    try:
        v = json.loads(inst)
        if isinstance(v, list) and v:
            return str(next(iter(v[-1].values())))
    except Exception:
        pass
    return inst


WIDGET_KIND = {
    "ButtonWidget": "Button", "DropdownWidget": "Dropdown", "DropdownBoxWidget": "Dropdown",
    "InputFieldWidget": "Input field", "CheckboxGroupWidget": "Checkbox", "RadioButtonGroupWidget": "Radio button",
    "InputControlWidget": "Filter", "DynamicTableWidget": "Table", "TableWidget": "Table", "VizWidget": "Chart",
    "SliderWidget": "Slider", "RangeSliderWidget": "Range slider", "DatePickerWidget": "Date picker",
    "SwitchWidget": "Switch", "ListBoxWidget": "List box", "TabStripWidget": "Tab strip",
    "TextAreaWidget": "Text area", "FilterLineWidget": "Filter line",
}


def _strip_html(t: str) -> str:
    t = re.sub(r"<[^>]+>", " ", t or "")
    return re.sub(r"\s+", " ", html.unescape(t)).strip()


def parse_story(content: dict, include_code: bool = True) -> dict:
    """contentlib getContent -> pages, dialogs, controls and their effects, scripts, calculations, settings."""
    cdata = content.get("cdata") or {}
    co = cdata.get("contentOptimized") or cdata.get("content") or {}
    ents = co.get("entities") or []
    if not ents:
        return {"error": "no entities (unknown story format)"}
    st = ents[0].get("data") or {}
    app_ent = next((x for x in ents if str(x.get("id", "")).endswith(":application")), {})
    app = app_ent.get("app") or {}
    names = {instance_key(k): v for k, v in (app.get("names") or {}).items()}
    events = {instance_key(k): v for k, v in (app.get("events") or {}).items() if v}
    by_id = {x.get("id"): x for x in ents}
    dataset_model = {x.get("id"): (x.get("data") or {}).get("modelId") for x in ents if x.get("type") == "dataset"}

    # calculations
    calc_ent = next((x for x in ents if str(x.get("id", "")).endswith(":calculation")), {})
    calcs = []
    for c in calc_ent.get("entities") or []:
        if c.get("isDeleted"):
            continue
        cid = c.get("id") or {}
        f = ((c.get("formula") or {}).get("text") or {}).get("display")
        calcs.append({"name": c.get("name"), "type": cid.get("type"), "subType": cid.get("subType"),
                      "formula": f, "restricted": bool(c.get("selections")), "description": c.get("description")})

    # context for the interaction graph
    pages_raw = st.get("pages") or []
    popup_title = {names.get(p.get("id")): p.get("title") for p in pages_raw
                   if (p.get("definition") or {}).get("role") == "popup" and names.get(p.get("id"))}
    page_title = {names.get(p.get("id")): p.get("title") for p in pages_raw if names.get(p.get("id"))}
    popup_buttons = {}
    for cp in app_ent.get("crossPagePopups") or []:
        pl = cp.get("payload") or {}
        popup_buttons[pl.get("pageId")] = [b for b in ((pl.get("footerSettings") or {}).get("buttons") or [])
                                           if b.get("visible", True)]
    gadgets, gadget_list = {}, []
    for g in app_ent.get("planningSequenceGadgets") or []:
        trig = (g.get("payload") or {}).get("trigger") or {}
        nm = names.get(instance_key(g.get("instanceId", "")))
        ref = trig.get("planningSequenceId")
        gadgets[nm] = ("data action", ref)
        gadget_list.append({"name": nm, "kind": "Data action trigger", "ref": ref,
                            "autoPublish": ((trig.get("executionSettings") or {}).get("autoPublish") or {}).get("enabled"),
                            "background": trig.get("autoRunInBackground")})
    for g in app_ent.get("multiActionGadgets") or []:
        md = {m.get("name"): m.get("value") for m in (g.get("payload") or {}).get("taskMetadata") or []}
        nm = names.get(instance_key(g.get("instanceId", "")))
        gadgets[nm] = ("multi action", md.get("selectedMultiActionsId"))
        gadget_list.append({"name": nm, "kind": "Multi action trigger", "ref": md.get("selectedMultiActionsId")})
    timers = {names.get(instance_key(t.get("instanceId", ""))) for t in app_ent.get("timers") or []}
    so_funcs = {}
    for so in app_ent.get("scriptObjects") or []:
        so_funcs[names.get(instance_key(so.get("instanceId", "")), "ScriptObject")] = \
            (so.get("payload") or {}).get("functionImplementations") or {}
    label_of: dict = {}

    def actions(code: str, depth: int = 0, seen=None) -> list:
        """Deterministic extraction of the effect of a script (regex on the script text)."""
        seen = seen if seen is not None else set()
        code = re.sub(r"/\*.*?\*/", " ", code or "", flags=re.S)
        code = re.sub(r"(?m)(^|[^:'\"])//.*$", r"\1", code)  # line comments (not URLs inside strings)
        out = []
        for m in re.finditer(r"\b(\w+)\.(open|close|execute|start|stop)\(", code):
            obj, verb = m.groups()
            if obj in popup_title and verb in ("open", "close"):
                out.append(f'{"opens" if verb == "open" else "closes"} dialog "{popup_title[obj]}"')
            elif obj in gadgets and verb == "execute":
                out.append(f"runs {gadgets[obj][0]} {gadgets[obj][1]}")
            elif obj in timers and verb in ("start", "stop"):
                out.append(f"{verb}s timer {obj}")
        for t in re.findall(r"Application\.setActivePage\(\s*(\w+)\s*\)", code):
            out.append(f'navigates to page "{page_title.get(t, t)}"')
        if re.search(r"NavigationUtils\.open(Story|Application)\(", code):
            out.append("opens another story/application")
        if re.search(r"NavigationUtils\.openUrl\(", code):
            out.append("opens an external link")
        for dim in re.findall(r"\.setDimensionFilter\(\s*[\"']([^\"']+)[\"']", code):
            out.append(f"filters by {dim}")
        for dim in re.findall(r"\.removeDimensionFilter\(\s*[\"']([^\"']+)[\"']", code):
            out.append(f"removes filter on {dim}")
        for var in re.findall(r"\.setVariableValue\(\s*[\"']([^\"']+)[\"']", code):
            out.append(f"sets variable {var}")
        shown = sorted(set(re.findall(r"\b(\w+)\.setVisible\(\s*true\s*\)", code)))
        hidden = sorted(set(re.findall(r"\b(\w+)\.setVisible\(\s*false\s*\)", code)))
        cond = sorted(set(re.findall(r"\b(\w+)\.setVisible\(\s*(?!true\b|false\b)[^)]", code)))
        for verb, objs in (("shows", shown), ("hides", hidden), ("shows/hides", cond)):
            if objs:
                lab = [f'"{label_of[o]}"' if label_of.get(o) else o for o in objs]
                out.append(f"{verb} " + (", ".join(lab) if len(lab) <= 4 else f"{len(lab)} controls"))
        if re.search(r"\.refreshData\(", code):
            out.append("refreshes data")
        if re.search(r"\.setUserInput\(", code):
            out.append("writes entered values into the planning table")
        if re.search(r"\.submitData\(", code):
            out.append("submits entered planning data")
        if re.search(r"\.publish\(", code):
            out.append("publishes a planning version")
        if re.search(r"\.revert\(", code):
            out.append("reverts a planning version")
        if re.search(r"\.export\w*\(", code):
            out.append("exports content")
        for msg in re.findall(r"Application\.showMessage\([^,]+,\s*\"([^\"]{3,140})\"", code):
            out.append(f'shows message "{msg}"')
        if depth < 3:
            for obj, fn in re.findall(r"\b(\w+)\.(\w+)\(", code):
                if obj in so_funcs and fn in so_funcs[obj] and (obj, fn) not in seen:
                    seen.add((obj, fn))
                    out += actions(so_funcs[obj][fn], depth + 1, seen)
        return list(dict.fromkeys(out))

    # first pass: labels of all controls (so that "shows X" can use the visible label)
    for p in pages_raw:
        for w in (p.get("content") or {}).get("widgets") or []:
            if not w:
                continue
            dfn = w.get("definition") or {}
            ent = by_id.get(dfn.get("entityId")) or {}
            nm = names.get(w.get("id")) or names.get(dfn.get("entityId"))
            lab = (ent.get("data") or {}).get("text") or (ent.get("data") or {}).get("placeholder")
            if nm and lab:
                label_of[nm] = str(lab)[:60]

    def widget_models(w) -> list:
        dfn = w.get("definition") or {}
        ent = by_id.get(dfn.get("entityId")) or {}
        ids = list(ent.get("datasets") or [])
        ids += re.findall(r'"datasetId":\s*"([^"]+)"', json.dumps(dfn)) if not ids else []
        return [dataset_model.get(i) for i in ids if dataset_model.get(i)]

    def controls_of(p) -> list:
        res = []
        for w in (p.get("content") or {}).get("widgets") or []:
            if not w:
                continue
            cls = (w.get("class") or "").split(".")[-1]
            dfn = w.get("definition") or {}
            ent = by_id.get(dfn.get("entityId")) or {}
            nm = names.get(w.get("id")) or names.get(dfn.get("entityId"))
            ev = events.get(w.get("id")) or events.get(dfn.get("entityId")) or {}
            kind = WIDGET_KIND.get(cls)
            if not kind and not ev:
                continue
            label = (ent.get("data") or {}).get("text") or (ent.get("data") or {}).get("placeholder")
            if cls == "VizWidget":
                label = _strip_html((dfn.get("vizDefinition") or {}).get("htmlTitle") or "") or label
            acts = []
            for evn, code in ev.items():
                a = actions(code)
                if a:
                    acts.append(f"{evn}: " + "; ".join(a))
            res.append({"kind": kind or cls, "name": nm, "label": label, "events": sorted(ev.keys()),
                        "actions": acts, "models": sorted(set(widget_models(w)))})
        return res

    pages, n_handlers = [], sum(len(v) for v in events.values())
    for p in pages_raw:
        c = p.get("content") or {}
        widgets = [w for w in c.get("widgets") or [] if w]
        wcls = Counter((w.get("class") or "?").split(".")[-1] for w in widgets)
        texts = []
        for w in widgets:
            if (w.get("class") or "").endswith("TextWidget"):
                t = _strip_html((w.get("definition") or {}).get("text") or "")
                if t:
                    texts.append(t[:160])
        pev = events.get(p.get("id")) or {}
        role = (p.get("definition") or {}).get("role") or "page"
        page_actions = []
        buttons = []
        for k, v in pev.items():
            if k == "onButtonClick" and popup_buttons.get(p.get("id")):
                continue
            a = actions(v)
            if a:
                page_actions.append(f"{k}: " + "; ".join(a))
        if role == "popup":
            code = pev.get("onButtonClick") or ""
            for b in popup_buttons.get(p.get("id")) or []:
                seg = ""
                m = re.search(r"[\"']" + re.escape(str(b.get("id"))) + r"[\"']", code)
                if m:
                    nxt = [mm.start() for o in popup_buttons[p.get("id")] if o.get("id") != b.get("id")
                           for mm in [re.compile(r"[\"']" + re.escape(str(o.get("id"))) + r"[\"']").search(code, m.end())]
                           if mm]
                    seg = code[m.end():min(nxt) if nxt else len(code)]
                buttons.append({"id": b.get("id"), "label": b.get("text"), "closes": bool(b.get("close")),
                                "emphasized": bool(b.get("emphasized")), "actions": actions(seg) if seg else []})
        controls = controls_of(p)
        models = sorted({m for w in widgets for m in widget_models(w)})
        pages.append({"title": p.get("title"), "scriptName": names.get(p.get("id")),
                      "type": (p.get("definition") or {}).get("type"), "role": role,
                      "hidden": bool(p.get("hidden")), "widgets": len(widgets),
                      "widgetClasses": dict(wcls.most_common()), "pageEvents": sorted(pev.keys()),
                      "texts": texts[:15], "controls": controls, "dialogButtons": buttons,
                      "models": models, "pageActions": page_actions})
    handlers = []
    for iid, hs in events.items():
        for ev, code in hs.items():
            handlers.append({"object": names.get(iid, iid), "event": ev, "lines": (code or "").count("\n") + 1,
                             "hash": short_hash(code), **({"code": code} if include_code else {})})
    funcs = []
    for so in app_ent.get("scriptObjects") or []:
        pl = so.get("payload") or {}
        so_name = names.get(instance_key(so.get("instanceId", "")), "ScriptObject")
        for fn, code in (pl.get("functionImplementations") or {}).items():
            funcs.append({"object": so_name, "function": fn, "lines": (code or "").count("\n") + 1,
                          "hash": short_hash(code), **({"code": code} if include_code else {})})
    used_api = []

    def walk(prefix, d):
        for k, v in (d or {}).items():
            if isinstance(v, dict) and v:
                walk(f"{prefix}{k}.", v)
            else:
                used_api.append(prefix + k)
    walk("", app.get("usedApi"))
    datasets = [{"id": x.get("id"), "model": (x.get("data") or {}).get("modelId"),
                 "systemType": (x.get("data") or {}).get("systemType"), "isRemote": (x.get("data") or {}).get("isRemote")}
                for x in ents if x.get("type") == "dataset"]
    all_scripts = handlers + funcs
    return {
        "schemaVersion": co.get("version"), "optimized": bool(cdata.get("isOptimizedEnabled")),
        "pages": pages, "calculations": calcs, "datasets": datasets,
        "globalVars": [{"name": k, "type": (v or {}).get("type"), "description": (v or {}).get("description")}
                       for k, v in (app.get("globalVars") or {}).items()],
        "eventHandlers": handlers, "scriptFunctions": funcs, "planningTriggers": gadget_list,
        "usedScriptApi": sorted(used_api),
        "settings": {"planning": app.get("planning"), "navigation": (app.get("navigation") or {}).get("navigationType"),
                     "bookmarks": len(app_ent.get("bookmarks") or []), "timers": sorted(t for t in timers if t),
                     "loadInvisibleWidgets": app.get("loadInvisibleWidgets")},
        "hotspots": [{"where": f"{x['object']}.{x.get('function') or x.get('event')}", "lines": x["lines"]}
                     for x in sorted(all_scripts, key=lambda x: -x["lines"])[:10]],
        "stats": {"pages": sum(1 for p in pages if p["role"] != "popup"),
                  "dialogs": sum(1 for p in pages if p["role"] == "popup"),
                  "widgets": sum(p["widgets"] for p in pages),
                  "controlsWithEffect": sum(1 for p in pages for c in p["controls"] if c["actions"]),
                  "eventHandlers": n_handlers, "scriptFunctions": len(funcs),
                  "scriptLines": sum(h["lines"] for h in all_scripts),
                  "calculations": len(calcs), "globalVars": len(app.get("globalVars") or {}),
                  "planningTriggers": len(gadget_list)},
    }


def parse_data_action(obj: dict, include_code: bool = True) -> dict:
    d = obj.get("data") or {}
    steps = []
    for s in d.get("planningSteps") or []:
        sc = s.get("scriptContent") or None
        steps.append({"name": s.get("name"), "type": s.get("stepType"), "panel": s.get("panelType"),
                      "lines": sc.count("\n") + 1 if sc else 0, "hash": short_hash(sc) if sc else None,
                      **({"script": sc} if include_code else {})})
    return {"description": d.get("description") or (obj.get("metadata") or {}).get("description"),
            "defaultModel": d.get("defaultCubeId"), "steps": steps,
            "parameters": [p.get("name") or p.get("id") for p in d.get("parameters") or []]}


def parse_multi_action(obj: dict) -> dict:
    d = obj.get("data") or {}
    tasks = []
    for t in d.get("multiActionTasks") or []:
        md = {m.get("name"): m.get("value") for m in t.get("taskMetadata") or []}
        tasks.append({"id": t.get("id"), "name": t.get("name"), "type": t.get("taskType"),
                      "dataActionRef": md.get("dataActionId"),
                      "after": (t.get("taskDependency") or {}).get("dependentTaskId")})
    return {"description": d.get("description") or (obj.get("metadata") or {}).get("description"),
            "publicAPIAccess": d.get("publicAPIAccess"), "tasks": tasks,
            "parameters": [p.get("name") or p.get("id") for p in d.get("parameters") or []]}


# ============================================================================================ run
class Run:
    def __init__(self, s: dict):
        self.s = s
        self.out = Path(s["out"])
        self.raw = self.out / "raw"
        self.out.mkdir(parents=True, exist_ok=True)
        if s["keep_raw"]:
            self.raw.mkdir(exist_ok=True)
        if not s["host"]:
            raise SystemExit("no tenant: set host (config [tenant] host, SAC_HOST or --host). See HOWTO.md")
        self.c = Client(s["host"], s["min_interval"], s["internal"] == "on")
        print("[auth] requesting tokens ...")
        self.tt = technical_token(s)
        self.ut = user_token(s)
        if not (self.tt or self.ut):
            raise SystemExit("no token: set token_url plus SAC_CLIENT_ID/SAC_CLIENT_SECRET and/or a user token "
                             "(see HOWTO.md)")
        self.checks: list = []
        self.raw_written: set = set()
        self.facts: dict = {
            "schema": SCHEMA, "tool": f"sac_app_inventory {VERSION}", "tenant": s["host"], "runAt": now(),
            "mode": "internal" if s["internal"] == "on" else "public",
            "modeText": "published APIs + INTERNAL endpoints (unsupported)" if s["internal"] == "on"
            else "published APIs only",
            "tokens": {"technical": bool(self.tt), "user": bool(self.ut)}, "title": s["title"] or None}

    def save(self, name, body):
        if self.s["keep_raw"] and name:
            name = re.sub(r"[^A-Za-z0-9._$()'-]", "_", name).lstrip(".")[:150]
            (self.raw / name).write_bytes(body)
            self.raw_written.add(name)

    def call(self, area, what, path, *, prefer="tech", accept="application/json", save=None):
        tok, label, custom = (self.tt, "technical", True) if (prefer == "tech" and self.tt) else (self.ut, "user", False)
        if not tok:
            self.checks.append({"area": area, "what": what, "path": path, "status": "skipped",
                                "note": "no token of this kind"})
            return None
        try:
            try:
                code, body = self.c.get(path, tok, custom_auth=custom, accept=accept, label=label)
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                time.sleep(3)
                code, body = self.c.get(path, tok, custom_auth=custom, accept=accept, label=label)
            if code in (502, 503, 504):  # transient gateway error: one retry
                time.sleep(5)
                code, body = self.c.get(path, tok, custom_auth=custom, accept=accept, label=label)
        except PolicyViolation as ex:
            self.checks.append({"area": area, "what": what, "path": path, "status": "blocked", "note": str(ex)})
            return None
        except Exception as ex:
            self.checks.append({"area": area, "what": what, "path": path, "status": "error", "note": type(ex).__name__})
            return None
        self.save(save, body)
        ok = 200 <= code < 300 and not body.lstrip().startswith(b"<!DOCTYPE html")
        self.checks.append({"area": area, "what": what, "path": path, "status": code if ok else f"{code} (no data)",
                            "token": label, "bytes": len(body), "file": save})
        if not ok:
            return None
        return body if accept != "application/json" else jload(body)

    def odata_all(self, area, what, base, save, prefer="tech", page=1000, max_pages=20):
        res = []
        for i in range(max_pages):
            sep = "&" if "?" in base else "?"
            d = self.call(area, what if i == 0 else f"{what} (page {i + 1})",
                          f"{base}{sep}$top={page}&$skip={i * page}", prefer=prefer, save=f"{save}_{i}.json")
            r = odata_results(d)
            res += r
            if len(r) < page:
                break
        return res

    def filerepo_all(self, flt):
        res, path = [], "/api/v1/filerepository/Resources" + (f"?$filter={urllib.parse.quote(flt)}" if flt else "")
        for i in range(self.s["max_pages"]):
            d = self.call("Content", "filerepository/Resources" + (f" (page {i + 1})" if i else ""),
                          path, prefer="user", save=f"filerepository_{'target' if flt else 'all'}_{i}.json")
            if not isinstance(d, dict):
                break
            res += d.get("value", [])
            nxt = d.get("@odata.nextLink")
            if not nxt:
                break
            u = urllib.parse.urlparse(nxt)
            path = u.path + ("?" + u.query if u.query else "")
            if not path.startswith("/api/"):
                path = "/api/v1/filerepository/" + path.lstrip("/")
            if not path.startswith("/api/v1/filerepository/Resources"):
                self.checks.append({"area": "Content", "what": "filerepository next page", "path": "(not followed)",
                                    "status": "blocked", "note": "next link points to another collection"})
                break
        return res

    # ------------------------------------------------------------------ 1 tenant inventory
    def inventory(self):
        print("[1/4] tenant inventory ...")
        stories = self.call("Content", "stories?include=models", "/api/v1/stories?include=models",
                            save="stories.json") or []
        self.call("Content", "$metadata (search index model)", "/api/v1/$metadata", accept="application/xml",
                  save="content_metadata.xml")
        resources = self.odata_all("Content", "Resources (search index)", "/api/v1/Resources?$format=json", "resources")
        repos = self.odata_all("Content", "Repositories (stories + folders)", "/api/v1/Repositories?$format=json",
                               "repositories")
        models = self.call("Data import", "dataimport/models (model list)", "/api/v1/dataimport/models",
                           save="dataimport_models.json") or []
        if isinstance(models, dict):
            models = models.get("models") or models.get("value") or []
        provs = self.call("Data export", "providers", "/api/v1/dataexport/administration/Namespaces('sac')/Providers",
                          save="des_providers.json")
        provs = (provs or {}).get("value", [])
        self.call("Users and teams", "SCIM Users (reachability only)", "/api/v1/scim/Users?count=1",
                  save="scim_users.json")
        files = self.filerepo_all(None) if (self.ut and self.s["full_filerepo"]) else []
        years = Counter((x.get("changed") or "")[:4] for x in stories)
        remote = Counter()
        for x in stories:
            for m in x.get("models") or []:
                if m.get("remoteConnection") or m.get("connectionType"):
                    remote[(m.get("remoteConnection") or {}).get("systemType") or m.get("connectionType") or "remote"] += 1
        self.facts["tenantInventory"] = {
            "stories": len(stories), "storiesByLastChangeYear": dict(sorted(years.items())),
            "storiesWithPlanningModel": sum(1 for x in stories if any(m.get("isPlanning") for m in x.get("models") or [])),
            "storiesWithoutModel": sum(1 for x in stories if not x.get("models")),
            "liveModelUsesBySystem": dict(remote.most_common()),
            "resourcesIndexed": len(resources),
            "storiesWithIndexedPages": sum(1 for r in resources if (r.get("storyPages") or {}).get("results")),
            "folders": sum(1 for r in repos if r.get("type") == "FOLDER"),
            "models": len(models), "exportProviders": len(provs),
            "objectsByType": dict(Counter(x.get("resourceType") for x in files).most_common()) if files else None,
        }
        self.stories, self.resources, self.repos, self.models = stories, resources, repos, models
        self.model_name = {m.get("modelID"): m.get("modelName") for m in models}
        self.provider_ids = {p.get("ProviderID") for p in provs}

    # ------------------------------------------------------------------ 2 drill-down
    def name_match(self, n: str) -> bool:
        s = self.s
        n = n or ""
        if s["exclude"] and re.search(s["exclude"], n):
            return False
        if s["regex"]:
            return bool(re.search(s["regex"], n))
        if s["prefix"]:
            return n.startswith(s["prefix"])
        return False

    def drill(self):
        print("[2/4] drill-down into the application ...")
        s, people = self.s, self.s["show_people"]
        res_by_id = {r.get("resourceId"): r for r in self.resources}
        repo_by_id = {r.get("id"): r for r in self.repos}

        def folder_path(sid):
            r = res_by_id.get(sid) or {}
            if r.get("ancestorPath"):
                try:
                    return " / ".join(json.loads(r["ancestorPath"]))
                except Exception:
                    return str(r["ancestorPath"])
            return (repo_by_id.get((repo_by_id.get(sid) or {}).get("parentId")) or {}).get("name")

        explicit = {x.strip() for x in s["stories"].split(",") if x.strip()}
        name_filter = bool(s["prefix"] or s["regex"])
        if not (name_filter or s["folder"] or explicit):
            raise SystemExit("no selection: give --prefix, --regex, --folder and/or --stories (see --help)")
        tstories = []
        for x in self.stories:
            nm, fp = x.get("name") or "", (folder_path(x["id"]) or "")
            if x["id"] in explicit or nm in explicit:
                tstories.append(x)
                continue
            if s["exclude"] and re.search(s["exclude"], nm):
                continue
            ok = (self.name_match(nm) if name_filter else True) and \
                 (s["folder"].lower() in fp.lower() if s["folder"] else True)
            if ok and (name_filter or s["folder"]):
                tstories.append(x)
        sel = []
        if s["regex"]:
            sel.append(f"regex {s['regex']}")
        elif s["prefix"]:
            sel.append(f"prefix {s['prefix']}")
        if s["folder"]:
            sel.append(f"folder contains '{s['folder']}'")
        if explicit:
            sel.append(f"{len(explicit)} explicit stories")
        if s["exclude"]:
            sel.append(f"excluding {s['exclude']}")
        objs = []
        if self.ut and name_filter:
            flt = "startswith(name,'" + s["prefix"].replace("'", "''") + "')" if s["prefix"] and not s["regex"] else None
            objs = [o for o in self.filerepo_all(flt) if self.name_match(o.get("name"))]
        note = None
        if not self.ut:
            note = "listing data actions, multi actions and dimensions needs a user token (file repository)"
        elif not name_filter:
            note = "objects are listed by name; give --prefix or --regex to list data actions and multi actions"
        app = {"selector": "; ".join(sel), "stories": [], "models": [], "objectsNote": note,
               "objects": [{"name": o.get("name"), "type": o.get("resourceType"), "subtype": o.get("resourceSubtype"),
                            "description": o.get("description"), "modified": odate(o.get("modifiedTime")),
                            **({"modifiedBy": o.get("modifiedBy")} if people else {}),
                            "objectId": o.get("objectId"), "folderType": o.get("folderType")} for o in objs]}
        model_ids = set()
        tstories = [x for x in tstories if RX_SAFE_ID.match(str(x.get("id") or ""))]
        for x in tstories:
            sid = x["id"]
            res = res_by_id.get(sid) or {}
            nav = {}
            for n in ("resourceModels", "storyPages", "isValid", "resourceQueryValidationStatusInfos",
                      "resourcePermissions"):
                d = self.call("Content", f"Resources('<id>')/{n}", f"/api/v1/Resources('{sid}')/{n}?$format=json",
                              save=f"res_{sid}_{n}.json")
                nav[n] = odata_results(d) if isinstance(d, dict) else None
            item = {
                "id": sid, "name": x.get("name"), "description": x.get("description"),
                "created": odate(x.get("created")), "changed": odate(x.get("changed")),
                **({"createdBy": x.get("createdBy"), "changedBy": x.get("changedBy")} if people else {}),
                "folderPath": folder_path(sid), "isPublic": res.get("isPublic"), "isMobile": res.get("isMobile"),
                "models": [{"id": (m.get("modelId") or "").split(":")[-1], "name": m.get("name"),
                            "isPlanning": bool(m.get("isPlanning")), "connection": m.get("connectionName"),
                            "systemType": m.get("systemType")}
                           for m in (nav["resourceModels"] or [])] or
                          [{"id": m["id"].split(":")[-1], "name": self.model_name.get(m["id"].split(":")[-1]),
                            "isPlanning": m.get("isPlanning")} for m in x.get("models") or []],
                "isValid": (nav["isValid"] or [{}])[0].get("isValid") if nav["isValid"] else None,
                "queryValidationIssues": nav["resourceQueryValidationStatusInfos"],
                "indexedPages": [{"seq": p.get("sequenceNumber"), "name": p.get("name"), "type": p.get("type")}
                                 for p in nav["storyPages"] or []],
                "callerPermissions": {k: v for k, v in ((nav["resourcePermissions"] or [{}])[0]).items()
                                      if k.startswith("is")} if nav["resourcePermissions"] else None,
            }
            app["stories"].append(item)
            model_ids |= {m["id"] for m in item["models"] if m["id"]}
        for o in app["objects"]:
            if o["type"] == "CUBE" and o.get("objectId"):
                model_ids.add(o["objectId"].split(":")[-1])
        for mid in sorted(i for i in model_ids if RX_SAFE_ID.match(str(i))):
            m = {"id": mid, "name": self.model_name.get(mid)}
            det = self.call("Data import", "dataimport/models/<id>", f"/api/v1/dataimport/models/{mid}",
                            prefer="user" if self.ut else "tech", save=f"dis_model_{mid}.json")
            if isinstance(det, dict):
                m["versions"] = [v.get("id") + (f" ({v.get('description')})" if v.get("description") else "")
                                 for v in det.get("versions") or [] if v.get("id")] or None
                m["importTypes"] = [t.get("importType") for t in det.get("importTypes") or []]
            meta = self.call("Data import", "dataimport/models/<id>/metadata",
                             f"/api/v1/dataimport/models/{mid}/metadata",
                             prefer="user" if self.ut else "tech", save=f"dis_meta_{mid}.json")
            if isinstance(meta, dict):
                fd = meta.get("factData") or {}
                m["factColumns"] = [{"name": c.get("columnName"), "type": c.get("columnDataType"),
                                     "key": c.get("isKey")} for c in fd.get("columns") or []]
            if mid in self.provider_ids:
                xml = self.call("Data export", "providers/<id>/$metadata",
                                f"/api/v1/dataexport/providers/sac/{mid}/$metadata", accept="application/xml",
                                save=f"des_metadata_{mid}.xml")
                if xml:
                    m["structure"] = parse_des_metadata(xml.decode("utf-8", "replace"))
            else:
                m["structure"] = None
                m["structureNote"] = "not an export provider (live or seamless model): structure lives in the source system"
            app["models"].append(m)
        self.facts["application"] = app
        self.tstories = tstories

    # ------------------------------------------------------------------ 3 internal (optional)
    def internal(self):
        f = self.facts
        if self.s["internal"] != "on":
            f["internal"] = None
            return
        print("[3/4] INTERNAL: story, data action and multi action definitions ...")
        if not self.ut:
            f["internal"] = {"error": "internal mode needs a user token (SAC_USER_TOKEN, refresh token or --login)"}
            return
        if not self.s.get("accept_internal_risk"):
            raise SystemExit("internal mode needs --accept-internal-risk")
        inc = self.s["include_code"]
        out = {"stories": [], "dataActions": [], "multiActions": [], "errors": []}
        for x in self.tstories:
            try:
                code, body = self.c.internal_post("contentlib", "getContent", {"resourceId": x["id"]}, self.ut)
            except (PolicyViolation, urllib.error.URLError, TimeoutError, ConnectionError) as ex:
                out["stories"].append({"id": x["id"], "name": x["name"], "error": f"{type(ex).__name__}: {ex}"})
                continue
            self.save(f"INTERNAL_story_{x['id']}.json", body)
            d = jload(body)
            self.checks.append({"area": "INTERNAL", "what": "contentlib getContent (story definition)",
                                "path": "/sap/fpa/services/rest/epm/contentlib", "status": code, "token": "user",
                                "bytes": len(body)})
            try:
                parsed = parse_story(d, inc) if isinstance(d, dict) and 200 <= code < 300 else {"error": f"HTTP {code}"}
            except Exception as ex:  # unknown story format must not end the run
                parsed = {"error": f"story format not understood ({type(ex).__name__})"}
            out["stories"].append({"id": x["id"], "name": x["name"], **parsed})
        objs = f["application"]["objects"]
        queue = OrderedDict()
        for o in objs:
            if o["type"] in ("PLANNINGSEQUENCE", "MULTIACTIONS"):
                if RX_OBJ_ID.fullmatch(str(o.get("objectId") or "")):
                    queue[o["objectId"]] = o.get("name")
                else:
                    out["errors"].append({"object": o.get("name"), "error": "object ID has an unexpected format, not read"})
        if self.s["follow_references"]:
            for st in out["stories"]:
                for g in st.get("planningTriggers") or []:
                    if g.get("ref") and RX_OBJ_ID.fullmatch(str(g["ref"])):
                        queue.setdefault(g["ref"], None)
        done = set()
        while queue:
            oid, nm = queue.popitem(last=False)
            if oid in done:
                continue
            done.add(oid)
            typ, pkg, rid = oid.split(":", 2)
            try:
                code, body = self.c.internal_post("objectmgr", "readObject", {
                    "p1": {"name": rid, "type": typ, "package": pkg}, "p2": False,
                    "p3": {"bUseTempService": True, "resourceOptions": {"metadata": {"name": True, "description": True}}}},
                    self.ut)
            except (urllib.error.URLError, TimeoutError, ConnectionError) as ex:
                out["errors"].append({"object": nm or oid, "error": type(ex).__name__})
                continue
            self.save(f"INTERNAL_{typ}_{rid}.json", body)
            self.checks.append({"area": "INTERNAL", "what": f"objectmgr readObject ({typ})",
                                "path": "/sap/fpa/services/rest/epm/objectmgr", "status": code, "token": "user",
                                "bytes": len(body)})
            d = jload(body)
            if not isinstance(d, dict) or not isinstance(d.get("data"), dict):
                out["errors"].append({"object": nm or oid, "error": f"HTTP {code}, no definition returned"})
                continue
            name = nm or d["data"].get("name") or rid
            try:
                parsed = parse_data_action(d, inc) if typ == "PLANNINGSEQUENCE" else parse_multi_action(d)
            except Exception as ex:
                out["errors"].append({"object": name, "error": f"definition not understood ({type(ex).__name__})"})
                continue
            if typ == "PLANNINGSEQUENCE":
                da = {"name": name, "objectId": oid, "matchedBySelection": nm is not None, **parsed}
                da["defaultModelName"] = self.model_name.get(da.get("defaultModel"))
                out["dataActions"].append(da)
            else:
                ma = {"name": name, "objectId": oid, "matchedBySelection": nm is not None, **parsed}
                out["multiActions"].append(ma)
                if self.s["follow_references"]:
                    for t in ma["tasks"]:
                        ref = str(t.get("dataActionRef") or "")
                        if RX_OBJ_ID.fullmatch(ref) and ref not in done:
                            queue.setdefault(ref, None)
        # model names on pages/controls (dataset modelId may be an ID or a technical name)
        for st in out["stories"]:
            for pg in st.get("pages") or []:
                pg["models"] = sorted({self.model_name.get(m, m) for m in pg.get("models") or []})
                for c in pg.get("controls") or []:
                    c["models"] = sorted({self.model_name.get(m, m) for m in c.get("models") or []})
            for dsx in st.get("datasets") or []:
                dsx["modelName"] = self.model_name.get(dsx.get("model"), dsx.get("model"))
        f["internal"] = out

    # ------------------------------------------------------------------ 4 write
    def write(self):
        print("[4/4] writing outputs ...")
        files = sorted(self.raw / n for n in self.raw_written)
        manifest = {"tool": self.facts["tool"], "tenant": self.s["host"], "runAt": self.facts["runAt"],
                    "mode": self.facts["mode"], "calls": self.c.log,
                    "writeCalls": sum(1 for x in self.c.log if x["method"] != "GET" and "INTERNAL" not in x["api"]),
                    "internalReadCalls": sum(1 for x in self.c.log if "INTERNAL" in x["api"]),
                    "files": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}}
        self.facts["checks"] = self.checks
        postprocess(self.facts)
        write_outputs(self.out, self.facts, manifest, self.s)


# ============================================================================================ post-processing
def postprocess(f: dict) -> None:
    """Pure function on facts: resolve object IDs to names, compute coverage and the dependency graph."""
    app = f.get("application") or {}
    intl = f.get("internal") or {}
    id2name = {o["objectId"]: o["name"] for o in app.get("objects") or [] if o.get("objectId")}
    for x in (intl.get("dataActions") or []) + (intl.get("multiActions") or []):
        if x.get("objectId"):
            id2name.setdefault(x["objectId"], x["name"])

    def res(t):
        return RX_OBJ_ID.sub(lambda m: id2name.get(m.group(0), m.group(0)), t) if isinstance(t, str) else t
    for st in intl.get("stories") or []:
        for pg in st.get("pages") or []:
            pg["pageActions"] = [res(x) for x in pg.get("pageActions") or []]
            for c in pg.get("controls") or []:
                c["actions"] = [res(x) for x in c.get("actions") or []]
            for b in pg.get("dialogButtons") or []:
                b["actions"] = [res(x) for x in b.get("actions") or []]
        for g in st.get("planningTriggers") or []:
            g["target"] = id2name.get(g.get("ref"), g.get("ref"))
    for ma in intl.get("multiActions") or []:
        for t in ma.get("tasks") or []:
            t["dataAction"] = id2name.get(t.get("dataActionRef"), t.get("dataActionRef"))
    f["publicCoverage"] = coverage(f)
    f["graph"] = build_graph(f)


def coverage(f: dict) -> list:
    app = f.get("application") or {}
    st, models, intl = app.get("stories") or [], app.get("models") or [], f.get("internal")
    has_int = bool(intl and not intl.get("error") and any(not x.get("error") for x in intl.get("stories") or []))
    rows = [
        ("Story inventory, change dates, folder path", "yes" if st else "-", "stories, Resources, Repositories"),
        ("Models per story", "yes" if st else "-", "Resources('<id>')/resourceModels"),
        ("Model structure: dimensions, attributes, measures, hierarchies",
         "yes" if any(m.get("structure") for m in models) else "partly", "data export $metadata, data import metadata"),
        ("Model versions", "yes" if any(m.get("versions") for m in models) else "needs user token",
         "dataimport/models/<id>"),
        ("Data actions, multi actions, dimensions as a list", "yes" if app.get("objects") else "needs user token + name filter",
         "filerepository/Resources"),
        ("Story validity / query errors", "yes" if any(x.get("isValid") is not None for x in st) else "not read",
         "Resources('<id>')/isValid"),
        ("Page list", "yes" if any(s.get("indexedPages") for s in st) else "rarely (search index usually empty)",
         "Resources('<id>')/storyPages"),
        ("Pages, dialogs, controls and their effect", "no", "internal only"),
        ("Scripts (event handlers, script objects)", "no", "internal only"),
        ("Calculated / restricted measures in the story", "no", "internal only"),
        ("Data action steps and advanced formulas", "no", "internal only"),
        ("Multi action step chain", "no", "internal only (public API: run + status)"),
    ]
    return [{"content": a, "published": b, "source": c, "thisRun": ("yes" if has_int and c.startswith("internal")
                                                                    else b)} for a, b, c in rows]


def build_graph(f: dict) -> dict:
    """Nodes in 4 columns (story | page/dialog | data action/multi action | model) and edges."""
    app, intl = f.get("application") or {}, f.get("internal") or {}
    nodes: OrderedDict = OrderedDict()
    edges: list = []

    def node(nid, label, col, kind):
        nodes.setdefault(nid, {"id": nid, "label": str(label if label not in (None, "") else "?"), "col": col,
                               "kind": kind})
        return nid

    def edge(a, b, label=""):
        if (a, b, label) not in edges and a != b:
            edges.append((a, b, label))
    for s in app.get("stories") or []:
        sid = node("S:" + s["name"], s["name"], 0, "story")
        if not intl.get("stories"):
            for m in s.get("models") or []:
                edge(sid, node("M:" + str(m.get("name") or m["id"]), m.get("name") or m["id"], 3, "model"))
    for st in intl.get("stories") or []:
        sid = node("S:" + st["name"], st["name"], 0, "story")
        for pg in st.get("pages") or []:
            pid = node(f"P:{st['name']}:{pg['title']}", pg["title"], 1, "dialog" if pg["role"] == "popup" else "page")
            edge(sid, pid)
            for m in pg.get("models") or []:
                edge(pid, node("M:" + m, m, 3, "model"))
            acts = [a for c in pg.get("controls") or [] for a in c.get("actions") or []]
            acts += pg.get("pageActions") or []
            acts += [a for b in pg.get("dialogButtons") or [] for a in b.get("actions") or []]
            for a in acts:
                for kind, nm in re.findall(r"runs (data action|multi action) ([^;]+)", a):
                    nm = nm.strip()
                    edge(pid, node(("D:" if kind == "data action" else "X:") + nm, nm, 2,
                                   "dataAction" if kind == "data action" else "multiAction"), "runs")
                for t in re.findall(r'opens dialog "([^"]+)"', a):
                    edge(pid, node(f"P:{st['name']}:{t}", t, 1, "dialog"), "opens")
    for ma in intl.get("multiActions") or []:
        xid = node("X:" + ma["name"], ma["name"], 2, "multiAction")
        for t in ma.get("tasks") or []:
            if t.get("dataAction"):
                edge(xid, node("D:" + t["dataAction"], t["dataAction"], 2, "dataAction"), "step")
    for da in intl.get("dataActions") or []:
        did = node("D:" + da["name"], da["name"], 2, "dataAction")
        m = da.get("defaultModelName") or da.get("defaultModel")
        if m:
            edge(did, node("M:" + m, m, 3, "model"), "default model")
    if not intl.get("dataActions"):
        for o in app.get("objects") or []:
            if o["type"] in ("PLANNINGSEQUENCE", "MULTIACTIONS"):
                node(("D:" if o["type"] == "PLANNINGSEQUENCE" else "X:") + o["name"], o["name"], 2,
                     "dataAction" if o["type"] == "PLANNINGSEQUENCE" else "multiAction")
    return {"nodes": list(nodes.values()), "edges": [{"from": a, "to": b, "label": c} for a, b, c in edges]}


# ============================================================================================ rendering helpers
def e(x) -> str:
    return html.escape("" if x is None else str(x))


def table(rows: list, cols: list, cls: str = "") -> str:
    if not rows:
        return "<p class=muted>none</p>"
    h = "".join(f"<th>{e(t)}</th>" for _, t in cols)
    b = "".join("<tr>" + "".join(f"<td>{v if k.startswith('_') else e(v)}</td>" for k, v in
                                 ((k, r.get(k)) for k, _ in cols)) + "</tr>" for r in rows)
    return f"<div class=tw><table class='{cls} filterable'><thead><tr>{h}</tr></thead><tbody>{b}</tbody></table></div>"


def badge(status) -> str:
    s = str(status)
    c = "ok" if s.startswith("2") else ("skip" if s in ("skipped", "blocked") else "bad")
    return f"<span class='b {c}'>{e(s)}</span>"


def kpis(items) -> str:
    return "<div class=kpis>" + "".join(f"<div class=kpi><b>{e(v if v is not None else '-')}</b><span>{e(k)}</span></div>"
                                        for k, v in items) + "</div>"


def mask(f: dict, manifest: dict, s: dict):
    if not s.get("mask_tenant"):
        return f, manifest
    host = f.get("tenant") or ""
    txt = json.dumps(f).replace(host, "<tenant>") if host else json.dumps(f)
    mtxt = json.dumps(manifest).replace(host, "<tenant>") if host else json.dumps(manifest)
    return json.loads(txt), json.loads(mtxt)


def svg_graph(g: dict) -> str:
    """Layered dependency graph as inline SVG (no external libraries)."""
    cols = [[n for n in g["nodes"] if n["col"] == c] for c in range(4)]
    if not g["nodes"]:
        return "<p class=muted>no graph</p>"
    W, BW, BH, GAP, TOP = 1120, 230, 26, 10, 34
    xs = [10, 300, 590, 880]
    pos = {}
    for c, col in enumerate(cols):
        for i, n in enumerate(col):
            pos[n["id"]] = (xs[c], TOP + i * (BH + GAP))
    H = TOP + max(len(c) for c in cols) * (BH + GAP) + 10
    p = [f"<svg class=graph viewBox='0 0 {W} {H}' width='100%' role='img' aria-label='dependency graph'>",
         "<defs><marker id=ah viewBox='0 0 10 10' refX=9 refY=5 markerWidth=6 markerHeight=6 orient=auto-start-reverse>"
         "<path d='M0,0 L10,5 L0,10 z' class=ahd /></marker></defs>"]
    for c, t in enumerate(["Stories", "Pages and dialogs", "Data actions / multi actions", "Models"]):
        p.append(f"<text x={xs[c]} y=18 class=gh>{t}</text>")
    for ed in g["edges"]:
        if ed["from"] not in pos or ed["to"] not in pos:
            continue
        (x1, y1), (x2, y2) = pos[ed["from"]], pos[ed["to"]]
        y1, y2 = y1 + BH / 2, y2 + BH / 2
        if x2 > x1:
            sx, tx = x1 + BW, x2
            d = f"M{sx},{y1} C{sx + 50},{y1} {tx - 50},{y2} {tx},{y2}"
        else:
            sx = x1 + BW
            d = f"M{sx},{y1} C{sx + 45},{y1} {sx + 45},{y2} {sx},{y2}"
        p.append(f"<path d='{d}' class='ge {e(ed['label'])}' marker-end='url(#ah)'><title>{e(ed['label'])}</title></path>")
    for n in g["nodes"]:
        x, y = pos[n["id"]]
        full = str(n.get("label") or "?")
        lab = full if len(full) <= 32 else full[:31] + "..."
        p.append(f"<g class='gn {n['kind']}'><rect x={x} y={y} width={BW} height={BH} rx=6 />"
                 f"<text x={x + 8} y={y + 17}>{e(lab)}</text><title>{e(full)} ({n['kind']})</title></g>")
    p.append("</svg>")
    return "".join(p)


CSS = """
:root{--bg:#ffffff;--fg:#1b2230;--mut:#5f6b7d;--line:#e3e7ee;--acc:#1f5fbf;--accb:#e9f0fc;--card:#f6f8fb;
--ok:#067647;--okb:#e6f6ec;--bad:#b42318;--badb:#fdecea;--warn:#9a4a00;--warnb:#fff4e0;--side:#f2f4f8;
--story:#d8e6fb;--page:#e7f3e9;--dialog:#fff1d6;--da:#f3e5fb;--ma:#fde3ec;--model:#e2f2f6}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#11151c;--fg:#e4e8ef;--mut:#9aa5b5;--line:#272e39;
--acc:#7fb0ff;--accb:#172338;--card:#171c25;--ok:#5ad08f;--okb:#10291c;--bad:#ff8a80;--badb:#311616;--warn:#ffc266;
--warnb:#2e2412;--side:#141922;--story:#1d2c45;--page:#1a2e22;--dialog:#33291a;--da:#2c2036;--ma:#361d28;--model:#17303a}}
:root[data-theme=dark]{--bg:#11151c;--fg:#e4e8ef;--mut:#9aa5b5;--line:#272e39;--acc:#7fb0ff;--accb:#172338;--card:#171c25;
--ok:#5ad08f;--okb:#10291c;--bad:#ff8a80;--badb:#311616;--warn:#ffc266;--warnb:#2e2412;--side:#141922;--story:#1d2c45;
--page:#1a2e22;--dialog:#33291a;--da:#2c2036;--ma:#361d28;--model:#17303a}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;font:14px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,Arial,sans-serif;background:var(--bg);color:var(--fg)}
.layout{display:grid;grid-template-columns:250px 1fr;min-height:100vh}
nav{position:sticky;top:0;height:100vh;overflow:auto;background:var(--side);border-right:1px solid var(--line);padding:18px 14px}
nav a{display:block;color:var(--fg);text-decoration:none;padding:3px 8px;border-radius:6px;font-size:13px}
nav a:hover{background:var(--accb)}nav a.sub{padding-left:20px;color:var(--mut)}
nav .brand{font-weight:700;font-size:15px;margin-bottom:10px}
main{padding:24px 28px;max-width:1240px;min-width:0}
h1{font-size:24px;margin:0 0 4px}h2{font-size:18px;margin:34px 0 10px;padding-bottom:6px;border-bottom:1px solid var(--line)}
h3{font-size:15px;margin:22px 0 8px}h4{font-size:14px;margin:16px 0 6px}
.muted{color:var(--mut)}.small{font-size:12px}
.banner{border:2px solid var(--bad);background:var(--badb);color:var(--fg);border-radius:10px;padding:12px 16px;margin:14px 0}
.banner b{color:var(--bad)}.banner.ok{border-color:var(--ok);background:var(--okb)}.banner.ok b{color:var(--ok)}
.kpis{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:10px;margin:10px 0 14px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 14px}
.kpi b{display:block;font-size:22px;line-height:1.2}.kpi span{color:var(--mut);font-size:12px}
.tw{overflow-x:auto}table{border-collapse:collapse;width:100%;margin:6px 0 14px;font-size:13px}
th,td{border-bottom:1px solid var(--line);padding:6px 9px;text-align:left;vertical-align:top}
th{color:var(--mut);font-weight:600;position:sticky;top:0;background:var(--bg)}
tr:hover td{background:var(--card)}
.b{border-radius:10px;padding:1px 8px;font-size:12px;white-space:nowrap}.ok{background:var(--okb);color:var(--ok)}
.bad{background:var(--badb);color:var(--bad)}.skip{background:var(--warnb);color:var(--warn)}
.pill{display:inline-block;border-radius:999px;padding:1px 9px;font-size:12px;margin:1px 3px 1px 0;background:var(--accb);color:var(--acc)}
.card{border:1px solid var(--line);border-radius:12px;padding:12px 16px;margin:12px 0;background:var(--bg)}
.card.dialog{border-left:4px solid #d39a2c}.card.page{border-left:4px solid #3c9a5f}
details{margin:6px 0}summary{cursor:pointer}
pre{white-space:pre-wrap;background:var(--card);border:1px solid var(--line);padding:10px;border-radius:8px;font-size:12px;
max-height:380px;overflow:auto}code{font-size:12px}
.toolbar{display:flex;gap:8px;align-items:center;margin:10px 0 4px;flex-wrap:wrap}
input[type=search]{flex:1;min-width:220px;padding:7px 10px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--fg)}
button.tg{padding:6px 10px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--fg);cursor:pointer}
svg.graph{background:var(--card);border:1px solid var(--line);border-radius:12px}
svg .gh{font-size:12px;font-weight:600;fill:var(--mut)}
svg .gn rect{stroke:var(--line);stroke-width:1}svg .gn text{font-size:11.5px;fill:var(--fg)}
svg .story rect{fill:var(--story)}svg .page rect{fill:var(--page)}svg .dialog rect{fill:var(--dialog)}
svg .dataAction rect{fill:var(--da)}svg .multiAction rect{fill:var(--ma)}svg .model rect{fill:var(--model)}
svg .ge{fill:none;stroke:var(--mut);stroke-opacity:.45;stroke-width:1.2}svg .ge.runs{stroke:#b04fd0;stroke-opacity:.8}
svg .ge.opens{stroke:#d39a2c;stroke-opacity:.8}svg .ge.model{stroke:#2a8aa8;stroke-opacity:.8}svg .ahd{fill:var(--mut)}
.legend span{display:inline-block;margin-right:12px;font-size:12px}.legend i{display:inline-block;width:12px;height:12px;
border-radius:3px;margin-right:4px;vertical-align:-2px;border:1px solid var(--line)}
footer{margin:40px 0 10px;color:var(--mut);font-size:12px}
@media (max-width:860px){.layout{grid-template-columns:1fr}nav{position:static;height:auto}main{padding:16px}}
@media print{nav,.toolbar{display:none}.layout{display:block}details{display:block}}
"""

JS = """
const q=document.getElementById('q');
q&&q.addEventListener('input',()=>{const v=q.value.toLowerCase();
document.querySelectorAll('table.filterable tbody tr').forEach(r=>{r.style.display=!v||r.textContent.toLowerCase().includes(v)?'':'none'});
document.querySelectorAll('.card[data-s]').forEach(c=>{c.style.display=!v||c.textContent.toLowerCase().includes(v)?'':'none'});});
const t=document.getElementById('theme');
t&&t.addEventListener('click',()=>{const r=document.documentElement;const cur=r.getAttribute('data-theme');
const dark=cur?cur==='dark':matchMedia('(prefers-color-scheme: dark)').matches;r.setAttribute('data-theme',dark?'light':'dark');});
const x=document.getElementById('expand');
x&&x.addEventListener('click',()=>{const ds=document.querySelectorAll('main details');const open=[...ds].some(d=>!d.open);ds.forEach(d=>d.open=open);});
"""


# ============================================================================================ report.html
def render_html(f: dict, man: dict) -> str:
    app, ti, intl = f.get("application") or {}, f.get("tenantInventory") or {}, f.get("internal")
    has_int = intl is not None
    title = f.get("title") or f"SAC application: {app.get('selector') or '-'}"
    nav = [("overview", "Overview"), ("graph", "Dependency graph"), ("tenant", "Tenant at a glance"),
           ("app", "Application objects"), ("stories", "Stories"), ("models", "Data model")]
    if has_int:
        nav += [("ui", "Pages and dialogs"), ("scripts", "Scripts"), ("planning", "Data actions / multi actions")]
    nav += [("coverage", "What the published APIs cover"), ("log", "Call log")]
    sub = {"ui": [(f"st-{i}", s["name"]) for i, s in enumerate((intl or {}).get("stories") or [])]}
    p = ["<!doctype html><html lang=en><head><meta charset=utf-8>"
         "<meta name=viewport content='width=device-width,initial-scale=1'>"
         f"<title>{e(title)}</title><style>{CSS}</style></head><body><div class=layout><nav>"
         f"<div class=brand>SAC app inventory</div>"]
    for a, t in nav:
        p.append(f"<a href='#{a}'>{e(t)}</a>")
        for sa, st in sub.get(a, []):
            p.append(f"<a class=sub href='#{sa}'>{e(st)}</a>")
    p.append("</nav><main>")
    p.append(f"<h1 id=overview>{e(title)}</h1><p class=muted>{e(f['tool'])} &middot; run {e(f['runAt'])} UTC &middot; "
             f"tenant {e(f['tenant'])} &middot; selection: <b>{e(app.get('selector'))}</b></p>")
    if has_int:
        p.append(f"<div class=banner><b>Internal mode.</b> {e(INTERNAL_WARNING)}</div>")
    else:
        p.append("<div class='banner ok'><b>Published APIs only.</b> Read-only GET calls on published SAC REST "
                 "APIs. Pages, controls and scripts are not available in this mode.</div>")
    p.append("<div class=toolbar><input id=q type=search placeholder='Filter tables and cards ...'>"
             "<button class=tg id=expand>Expand/collapse all</button><button class=tg id=theme>Light/dark</button></div>")
    stats = Counter()
    for s in (intl or {}).get("stories") or []:
        stats.update(s.get("stats") or {})
    k = [("Stories", len(app.get("stories") or [])), ("Models", len(app.get("models") or [])),
         ("Objects", len(app.get("objects") or [])), ("Calls", len(man.get("calls") or [])),
         ("Write calls", man.get("writeCalls", 0))]
    if has_int:
        k += [("Pages", stats["pages"]), ("Dialogs", stats["dialogs"]), ("Controls with effect", stats["controlsWithEffect"]),
              ("Script lines", stats["scriptLines"]), ("Data actions", len(intl.get("dataActions") or [])),
              ("Multi actions", len(intl.get("multiActions") or []))]
    p.append(kpis(k))

    g = f.get("graph") or {"nodes": [], "edges": []}
    p.append("<h2 id=graph>Dependency graph</h2><p class='legend'>"
             "<span><i style='background:var(--story)'></i>story</span><span><i style='background:var(--page)'></i>page</span>"
             "<span><i style='background:var(--dialog)'></i>dialog</span><span><i style='background:var(--da)'></i>data action</span>"
             "<span><i style='background:var(--ma)'></i>multi action</span><span><i style='background:var(--model)'></i>model</span>"
             "</p>" + svg_graph(g) + "<p class='muted small'>Also as Mermaid in graph.mmd.</p>")

    p.append("<h2 id=tenant>Tenant at a glance</h2>" + kpis([
        ("Stories", ti.get("stories")), ("with planning model", ti.get("storiesWithPlanningModel")),
        ("without model", ti.get("storiesWithoutModel")), ("Folders", ti.get("folders")), ("Models", ti.get("models")),
        ("Export providers", ti.get("exportProviders")), ("Stories with indexed pages", ti.get("storiesWithIndexedPages"))]))
    p.append("<h4>Stories by year of last change</h4>" + table(
        [{"y": k2, "n": v} for k2, v in (ti.get("storiesByLastChangeYear") or {}).items()], [("y", "Year"), ("n", "Stories")]))
    if ti.get("liveModelUsesBySystem"):
        p.append("<h4>Live connections (model uses by system type)</h4>" + table(
            [{"s": k2, "n": v} for k2, v in ti["liveModelUsesBySystem"].items()], [("s", "System type"), ("n", "Uses")]))
    if ti.get("objectsByType"):
        p.append("<h4>File repository objects by type</h4>" + table(
            [{"t": k2, "n": v} for k2, v in ti["objectsByType"].items()], [("t", "Type"), ("n", "Count")]))

    p.append("<h2 id=app>Application objects</h2>")
    if app.get("objectsNote"):
        p.append(f"<p class=muted>{e(app['objectsNote'])}</p>")
    p.append(table(app.get("objects") or [], [("name", "Name"), ("type", "Type"), ("subtype", "Subtype"),
                                              ("description", "Description"), ("modified", "Changed"),
                                              ("modifiedBy", "By")]))
    p.append("<h2 id=stories>Stories</h2>")
    for s in app.get("stories") or []:
        p.append(f"<div class=card data-s><h3>{e(s['name'])}</h3><p>{e(s.get('description') or '')}</p>" + table([
            {"k": "ID", "v": s["id"]}, {"k": "Folder", "v": s.get("folderPath")},
            {"k": "Created", "v": " / ".join(str(x) for x in (s.get("created"), s.get("createdBy")) if x)},
            {"k": "Changed", "v": " / ".join(str(x) for x in (s.get("changed"), s.get("changedBy")) if x)},
            {"k": "Valid", "v": s.get("isValid")}, {"k": "Query errors", "v": len(s.get("queryValidationIssues") or [])},
            {"k": "Pages in search index", "v": len(s.get("indexedPages") or []) or "none"},
            {"k": "Permissions of the caller", "v": ", ".join(k2 for k2, v in (s.get("callerPermissions") or {}).items() if v)}],
            [("k", "Property"), ("v", "Value")]) +
            table(s.get("models") or [], [("name", "Model"), ("id", "ID"), ("isPlanning", "Planning"),
                                          ("systemType", "System"), ("connection", "Connection")]) + "</div>")

    p.append("<h2 id=models>Data model</h2>")
    for m in app.get("models") or []:
        stc = m.get("structure") or {}
        p.append(f"<details open class=card><summary><b>{e(m.get('name') or m['id'])}</b> "
                 f"<span class=muted>&middot; {len(stc.get('dimensions') or [])} dimensions &middot; "
                 f"{len(stc.get('measures') or [])} measures</span></summary>")
        if m.get("versions"):
            p.append("<p>Versions: " + "".join(f"<span class=pill>{e(v)}</span>" for v in m["versions"]) + "</p>")
        if stc:
            p.append(table([{"d": d["name"], "a": ", ".join(d.get("attributes") or [])} for d in stc["dimensions"]],
                           [("d", "Dimension"), ("a", "Attributes")]))
            p.append("<p><b>Measures:</b> " + "".join(f"<span class=pill>{e(x['name'])}</span>" for x in stc["measures"]) + "</p>")
            if stc.get("hierarchySets"):
                p.append(f"<p class=muted>Dimensions with hierarchies: {e(', '.join(stc['hierarchySets']))}</p>")
        elif m.get("factColumns"):
            p.append(table(m["factColumns"], [("name", "Column"), ("type", "Type"), ("key", "Key")]))
        if m.get("structureNote"):
            p.append(f"<p class=muted>{e(m['structureNote'])}</p>")
        p.append("</details>")

    if has_int:
        p.append("<h2 id=ui>Pages and dialogs <span class='b bad'>internal</span></h2>")
        if intl.get("error"):
            p.append(f"<p>{e(intl['error'])}</p>")
        for i, s in enumerate(intl.get("stories") or []):
            st = s.get("stats") or {}
            p.append(f"<h3 id=st-{i}>{e(s['name'])}</h3>")
            if s.get("error"):
                p.append(f"<p class=bad>{e(s['error'])}</p>")
                continue
            p.append(kpis([("Pages", st.get("pages")), ("Dialogs", st.get("dialogs")), ("Widgets", st.get("widgets")),
                           ("Controls with effect", st.get("controlsWithEffect")), ("Event handlers", st.get("eventHandlers")),
                           ("Script functions", st.get("scriptFunctions")), ("Script lines", st.get("scriptLines")),
                           ("Calculations", st.get("calculations"))]))
            sett = s.get("settings") or {}
            p.append(f"<p class='muted small'>Navigation: {e(sett.get('navigation'))} &middot; bookmarks: "
                     f"{e(sett.get('bookmarks'))} &middot; timers: {e(', '.join(sett.get('timers') or []) or 'none')}</p>")
            for pg in s.get("pages") or []:
                kind = "dialog" if pg["role"] == "popup" else "page"
                p.append(f"<div class='card {kind}' data-s><h4>{'Dialog' if kind == 'dialog' else 'Page'}: "
                         f"{e(pg['title'])}{' (hidden)' if pg.get('hidden') else ''} "
                         f"<span class='muted small'>{e(pg.get('scriptName'))} &middot; {e(pg.get('widgets'))} widgets</span></h4>")
                if pg.get("models"):
                    p.append("<p>Models: " + "".join(f"<span class=pill>{e(m)}</span>" for m in pg["models"]) + "</p>")
                if pg.get("texts"):
                    p.append("<details><summary>Texts on the page</summary><ul>" +
                             "".join(f"<li>{e(t)}</li>" for t in pg["texts"]) + "</ul></details>")
                if pg.get("pageActions"):
                    p.append("<p><b>When the page opens / changes:</b></p><ul>" +
                             "".join(f"<li>{e(a)}</li>" for a in pg["pageActions"]) + "</ul>")
                if pg.get("dialogButtons"):
                    p.append(table([{"label": b["label"], "a": "; ".join(b.get("actions") or []) or
                                     ("closes the dialog" if b.get("closes") else "")} for b in pg["dialogButtons"]],
                                   [("label", "Dialog button"), ("a", "Effect")]))
                ctr = [c for c in pg.get("controls") or [] if c.get("actions") or c["kind"] in
                       ("Button", "Dropdown", "Input field", "Filter", "Checkbox", "Radio button", "Switch")]
                if ctr:
                    p.append(table([{"kind": c["kind"], "label": c.get("label"), "name": c.get("name"),
                                     "a": " | ".join(c.get("actions") or [])} for c in ctr],
                                   [("kind", "Control"), ("label", "Label"), ("name", "Script name"), ("a", "Effect")]))
                p.append("</div>")
            if s.get("calculations"):
                p.append("<details><summary>Calculated and restricted measures</summary>" + table(
                    s["calculations"], [("name", "Name"), ("type", "Type"), ("formula", "Formula"),
                                        ("restricted", "Restricted")]) + "</details>")
        p.append("<h2 id=scripts>Scripts <span class='b bad'>internal</span></h2>")
        for s in intl.get("stories") or []:
            if s.get("error"):
                continue
            p.append(f"<h3>{e(s['name'])}</h3>")
            if s.get("hotspots"):
                p.append("<h4>Largest scripts</h4>" + table(s["hotspots"], [("where", "Script"), ("lines", "Lines")]))
            if s.get("usedScriptApi"):
                p.append("<details><summary>Scripting API used</summary><p>" + "".join(
                    f"<span class=pill>{e(x)}</span>" for x in s["usedScriptApi"]) + "</p></details>")
            if s.get("globalVars"):
                p.append("<details><summary>Global variables</summary>" + table(
                    s["globalVars"], [("name", "Name"), ("type", "Type"), ("description", "Description")]) + "</details>")
            sc = (s.get("scriptFunctions") or []) + (s.get("eventHandlers") or [])
            if sc:
                p.append("<details><summary>All scripts</summary>" + table(
                    [{**h, "_c": (f"<details><summary>{e(h.get('lines'))} lines</summary><pre>{e(h['code'])}</pre></details>"
                                  if h.get("code") is not None else f"{e(h.get('lines'))} lines")} for h in sc],
                    [("object", "Object"), ("function", "Function"), ("event", "Event"), ("_c", "Code")]) + "</details>")
        p.append("<h2 id=planning>Data actions and multi actions <span class='b bad'>internal</span></h2>")
        for d in intl.get("dataActions") or []:
            p.append(f"<details class=card><summary><b>{e(d['name'])}</b> <span class=muted>&middot; model "
                     f"{e(d.get('defaultModelName') or d.get('defaultModel'))} &middot; {len(d['steps'])} steps"
                     f"{'' if d.get('matchedBySelection', True) else ' &middot; found via reference'}</span></summary>"
                     f"<p>{e(d.get('description') or '')}</p>" + "".join(
                         f"<h4>{j + 1}. {e(x['name'])} <span class='muted small'>{e(x['type'])}</span></h4>" +
                         (f"<pre>{e(x['script'])}</pre>" if x.get("script") else "") for j, x in enumerate(d["steps"]))
                     + "</details>")
        for m in intl.get("multiActions") or []:
            p.append(f"<div class=card><h4>{e(m['name'])}</h4><p>{e(m.get('description') or '')}</p>" +
                     table([{"n": j + 1, **t} for j, t in enumerate(m["tasks"])],
                           [("n", "#"), ("name", "Step"), ("type", "Type"), ("dataAction", "Data action")]) + "</div>")

    p.append("<h2 id=coverage>What the published APIs cover</h2>" + table(
        f.get("publicCoverage") or [], [("content", "Documentation content"), ("published", "Published API"),
                                        ("thisRun", "This run"), ("source", "Source")]))
    p.append("<h2 id=log>Call log</h2>" + table(
        [{**c, "_s": badge(c["status"])} for c in f.get("checks") or []],
        [("area", "Area"), ("what", "Check"), ("_s", "Status"), ("token", "Token"), ("bytes", "Bytes"), ("path", "Path")]))
    p.append(f"<footer>Generated by {e(f['tool'])}. Read-only. Provided as is, without warranty of any kind. "
             "Raw data and hashes: manifest.json, raw/.</footer>")
    p.append(f"</main></div><script>{JS}</script></body></html>")
    return "\n".join(p)


# ============================================================================================ userdoc pack
def render_userdoc_pack(f: dict) -> str:
    """Deterministic fact sheet for an AI that writes the user guide or training. Facts only, no data values."""
    app, intl = f.get("application") or {}, f.get("internal")
    L = [f"# Fact pack: {f.get('title') or app.get('selector')}",
         f"Generated by {f['tool']} on {f['runAt']} UTC. Mode: **{f.get('modeText')}**.",
         "Source of each line: [F] = published API, [I] = internal story definition. No data values included.", ""]
    L.append("## Stories")
    for s in app.get("stories") or []:
        L.append(f"- [F] **{s['name']}**: {s.get('description') or '(no description)'}; folder "
                 f"{s.get('folderPath') or '?'}; models: {', '.join(str(m.get('name')) for m in s.get('models') or [])}; "
                 f"last changed {s.get('changed')}")
        if s.get("indexedPages"):
            L.append("  - [F] Pages in search index: " + ", ".join(str(p.get("name") or "?") for p in s["indexedPages"]))
    L += ["", "## Planning objects"]
    for o in app.get("objects") or []:
        if o["type"] in ("PLANNINGSEQUENCE", "MULTIACTIONS"):
            L.append(f"- [F] {'Data action' if o['type'] == 'PLANNINGSEQUENCE' else 'Multi action'} `{o['name']}`"
                     + (f": {o['description']}" if o.get("description") else ""))
    if app.get("objectsNote"):
        L.append(f"- Note: {app['objectsNote']}")
    L += ["", "## Data model (glossary)"]
    for m in app.get("models") or []:
        stc = m.get("structure") or {}
        L.append(f"### Model `{m.get('name') or m['id']}`")
        if m.get("versions"):
            L.append("- [F] Versions: " + ", ".join(m["versions"]))
        for d in stc.get("dimensions") or []:
            L.append(f"- [F] Dimension `{d['name']}`" + (f", attributes: {', '.join(d['attributes'])}" if d.get("attributes") else ""))
        if stc.get("measures"):
            L.append("- [F] Measures: " + ", ".join(f"`{x['name']}`" for x in stc["measures"]))
    if not intl:
        L += ["", "## Pages and interaction",
              "Not available: no published SAC API returns pages, controls, dialogs or flows. "
              "Sources for these: saved story pages (HTML/MHTML), screenshots, specifications."]
        return "\n".join(L) + "\n"
    for s in intl.get("stories") or []:
        if s.get("error"):
            continue
        L += ["", f"## Story {s['name']}: pages and interaction [I]"]
        for kind, title in (("page", "Page"), ("popup", "Dialog")):
            for p in [x for x in s.get("pages") or [] if (x["role"] == "popup") == (kind == "popup")]:
                L.append(f"### {title} \"{p['title']}\"" + (" (hidden)" if p.get("hidden") else ""))
                if p.get("models"):
                    L.append("- [I] Data from models: " + ", ".join(f"`{m}`" for m in p["models"]))
                if p.get("texts"):
                    L.append("- [I] Texts on the page: " + " | ".join(f"\"{t}\"" for t in p["texts"][:12]))
                for a in p.get("pageActions") or []:
                    ev, _, rest = a.partition(":")
                    L.append(f"- [I] Automatically ({ev}): {rest.strip()}")
                for b in p.get("dialogButtons") or []:
                    eff = "; ".join(b.get("actions") or []) or ("closes the dialog" if b.get("closes") else "(no effect found)")
                    L.append(f"- [I] Dialog button \"{b.get('label')}\": {eff}")
                for c in p.get("controls") or []:
                    if not c.get("actions") and c["kind"] in ("Table", "Chart"):
                        lab = f" \"{c['label']}\"" if c.get("label") else ""
                        L.append(f"- [I] {c['kind']}{lab} (`{c.get('name')}`)" +
                                 (f", data from {', '.join(c['models'])}" if c.get("models") else ""))
                        continue
                    lab = f" \"{c['label']}\"" if c.get("label") else ""
                    act = "; ".join(c.get("actions") or [])
                    L.append(f"- [I] {c['kind']}{lab} (`{c.get('name')}`)" + (f": {act}" if act else ""))
        trig = s.get("planningTriggers") or []
        if trig:
            L.append("- [I] Planning triggers in the story: " + "; ".join(
                f"{g['kind']} `{g.get('name')}` -> {g.get('target')}" +
                (" (auto-publish)" if g.get("autoPublish") else "") for g in trig))
        if s.get("globalVars"):
            L.append("- [I] Global variables (UI state): " + ", ".join(
                f"`{g['name']}`" + (f" ({g['description']})" if g.get("description") else "") for g in s["globalVars"][:40]))
    if intl.get("dataActions"):
        L += ["", "## Data actions [I]"]
        for d in intl["dataActions"]:
            L.append(f"- [I] `{d['name']}` on model `{d.get('defaultModelName') or d.get('defaultModel')}`"
                     + (f" - {d['description']}" if d.get("description") else "") + "; steps: "
                     + "; ".join(f"{x['name']} ({x['type']})" for x in d["steps"]))
    if intl.get("multiActions"):
        L += ["", "## Multi actions [I]"]
        for m in intl["multiActions"]:
            L.append(f"- [I] `{m['name']}`: " + " -> ".join(f"{t['name']} ({t.get('dataAction') or t['type']})"
                                                       for t in m["tasks"]))
    return "\n".join(L) + "\n"


# ============================================================================================ techdoc skeleton
def render_techdoc(f: dict, man: dict) -> str:
    app, intl, ti = f.get("application") or {}, f.get("internal") or {}, f.get("tenantInventory") or {}
    L = [f"# Technical documentation (skeleton): {f.get('title') or app.get('selector')}", "",
         f"> Generated deterministically by {f['tool']} on {f['runAt']} UTC, mode: {f.get('modeText')}. "
         "Sections marked TODO need human or AI input (purpose, business rules, design rationale).", "",
         "## 1. Application profile", "", "| Property | Value |", "|---|---|",
         f"| Selection | {app.get('selector')} |", f"| Stories | {len(app.get('stories') or [])} |",
         f"| Models | {len(app.get('models') or [])} |", f"| Objects | {len(app.get('objects') or [])} |",
         f"| Calls / write calls | {len(man.get('calls') or [])} / {man.get('writeCalls', 0)} |", "",
         "Purpose: TODO (from the specification)", "", "## 2. Objects", "", "| Name | Type | Changed |", "|---|---|---|"]
    for o in app.get("objects") or []:
        L.append(f"| {o['name']} | {o['type']} | {o.get('modified') or ''} |")
    L += ["", "## 3. Stories", ""]
    for s in app.get("stories") or []:
        L += [f"### {s['name']}", "", f"- Description: {s.get('description') or '-'}",
              f"- Folder: {s.get('folderPath') or '-'}", f"- Valid: {s.get('isValid')}",
              "- Models: " + ", ".join(f"{m.get('name')} ({'planning' if m.get('isPlanning') else 'analytic'})"
                                      for m in s.get("models") or []), ""]
    L += ["## 4. Data model", ""]
    for m in app.get("models") or []:
        stc = m.get("structure") or {}
        L += [f"### {m.get('name') or m['id']}", ""]
        if m.get("versions"):
            L.append("Versions: " + ", ".join(m["versions"]))
            L.append("")
        if stc.get("dimensions"):
            L += ["| Dimension | Attributes |", "|---|---|"]
            L += [f"| {d['name']} | {', '.join(d.get('attributes') or [])} |" for d in stc["dimensions"]]
            L += ["", "Measures: " + ", ".join(x["name"] for x in stc.get("measures") or []), ""]
        elif m.get("structureNote"):
            L += [m["structureNote"], ""]
    L += ["## 5. Data flow", "", "```mermaid", render_mermaid(f).strip(), "```", ""]
    if intl.get("stories"):
        L += ["## 6. Pages, dialogs and interaction", ""]
        for s in intl["stories"]:
            if s.get("error"):
                continue
            st = s.get("stats") or {}
            L += [f"### {s['name']}", "",
                  f"{st.get('pages')} pages, {st.get('dialogs')} dialogs, {st.get('widgets')} widgets, "
                  f"{st.get('eventHandlers')} event handlers, {st.get('scriptLines')} script lines, "
                  f"{st.get('calculations')} calculations.", "", "| Page / dialog | Models | Controls with effect |",
                  "|---|---|---|"]
            for pg in s.get("pages") or []:
                L.append(f"| {pg['title']}{' (dialog)' if pg['role'] == 'popup' else ''} | {', '.join(pg.get('models') or [])} "
                         f"| {sum(1 for c in pg.get('controls') or [] if c.get('actions'))} |")
            L.append("")
            if s.get("hotspots"):
                L += ["Largest scripts: " + ", ".join(f"{h['where']} ({h['lines']})" for h in s["hotspots"][:5]), ""]
            if s.get("calculations"):
                L += ["| Calculation | Type | Formula |", "|---|---|---|"]
                L += [f"| {c['name']} | {c.get('type')} | {str(c.get('formula') or '').replace('|', '/')} |"
                      for c in s["calculations"]]
                L.append("")
        L += ["## 7. Data actions", ""]
        for d in intl.get("dataActions") or []:
            L += [f"### {d['name']}", "", f"Model: {d.get('defaultModelName') or d.get('defaultModel')}. "
                  f"{d.get('description') or ''}", ""]
            L += [f"{j + 1}. {x['name']} ({x['type']}{', ' + str(x['lines']) + ' lines' if x.get('lines') else ''})"
                  for j, x in enumerate(d["steps"])]
            L.append("")
        L += ["## 8. Multi actions", ""]
        for m in intl.get("multiActions") or []:
            L += [f"### {m['name']}", ""] + [f"{j + 1}. {t['name']} ({t.get('dataAction') or t['type']})"
                                             for j, t in enumerate(m["tasks"])] + [""]
    L += ["## 9. Validation", ""]
    for s in app.get("stories") or []:
        L.append(f"- {s['name']}: valid = {s.get('isValid')}, query issues = {len(s.get('queryValidationIssues') or [])}")
    L += ["", "## 10. Coverage and gaps", "", "| Content | Published API | This run |", "|---|---|---|"]
    L += [f"| {r['content']} | {r['published']} | {r['thisRun']} |" for r in f.get("publicCoverage") or []]
    L += ["", "## 11. Open points", "", "- TODO: business purpose, owners (roles), planning calendar, authorizations, "
          "transport path, test evidence", ""]
    return "\n".join(L)


# ============================================================================================ mermaid / csv
def render_mermaid(f: dict) -> str:
    g = f.get("graph") or {"nodes": [], "edges": []}
    ids = {n["id"]: f"n{i}" for i, n in enumerate(g["nodes"])}
    shape = {"story": ('(["', '"])'), "page": ('["', '"]'), "dialog": ('[/"', '"/]'), "dataAction": ('{{"', '"}}'),
             "multiAction": ('[["', '"]]'), "model": ('[("', '")]')}
    L = ["flowchart LR"]
    for c, t in enumerate(["Stories", "Pages and dialogs", "Planning", "Models"]):
        members = [n for n in g["nodes"] if n["col"] == c]
        if not members:
            continue
        L.append(f'  subgraph c{c}["{t}"]')
        for n in members:
            a, b = shape.get(n["kind"], ('["', '"]'))
            L.append(f"    {ids[n['id']]}{a}{n['label'].replace(chr(34), chr(39))}{b}")
        L.append("  end")
    for ed in g["edges"]:
        lab = f"|{ed['label']}|" if ed["label"] else ""
        L.append(f"  {ids[ed['from']]} -->{lab} {ids[ed['to']]}")
    return "\n".join(L) + "\n"


class _SafeCsv:
    """csv.writer that neutralises formula-leading cells (=, +, -, @) for spreadsheet programs."""

    def __init__(self, buf):
        self.w = csv.writer(buf, lineterminator="\n")

    def writerow(self, row):
        self.w.writerow([("'" + c) if isinstance(c, str) and c[:1] in ("=", "+", "-", "@", "\t", "\r") else c
                         for c in ("" if c is None else str(c) for c in row)])


def render_csv(f: dict) -> str:
    buf = io.StringIO()
    w = _SafeCsv(buf)
    w.writerow(["kind", "name", "type", "parent", "detail"])
    app, intl = f.get("application") or {}, f.get("internal") or {}
    for s in app.get("stories") or []:
        w.writerow(["story", s["name"], "STORY", s.get("folderPath") or "", ", ".join(str(m.get("name")) for m in s.get("models") or [])])
    for o in app.get("objects") or []:
        w.writerow(["object", o["name"], o["type"], "", o.get("modified") or ""])
    for m in app.get("models") or []:
        for d in (m.get("structure") or {}).get("dimensions") or []:
            w.writerow(["dimension", d["name"], "DIMENSION", m.get("name") or m["id"], ", ".join(d.get("attributes") or [])])
    for s in intl.get("stories") or []:
        for pg in s.get("pages") or []:
            w.writerow(["page" if pg["role"] != "popup" else "dialog", pg["title"], pg["role"], s["name"], f"{pg['widgets']} widgets"])
            for c in pg.get("controls") or []:
                w.writerow(["control", c.get("label") or c.get("name"), c["kind"], f"{s['name']} / {pg['title']}",
                            " | ".join(c.get("actions") or [])])
    for d in intl.get("dataActions") or []:
        for x in d["steps"]:
            w.writerow(["data action step", x["name"], x["type"], d["name"], f"{x.get('lines') or 0} lines"])
    for m in intl.get("multiActions") or []:
        for t in m["tasks"]:
            w.writerow(["multi action step", t["name"], t["type"], m["name"], t.get("dataAction") or ""])
    return buf.getvalue()


# ============================================================================================ diff
def _index(f: dict) -> dict:
    """Flatten facts into comparable keys -> fingerprints."""
    idx: dict = {}
    app, intl = f.get("application") or {}, f.get("internal") or {}
    for s in app.get("stories") or []:
        idx[f"story | {s['name']}"] = s.get("changed")
    for o in app.get("objects") or []:
        idx[f"object | {o['type']} | {o['name']}"] = o.get("modified")
    for m in app.get("models") or []:
        mn = m.get("name") or m["id"]
        for d in (m.get("structure") or {}).get("dimensions") or []:
            idx[f"model {mn} | dimension | {d['name']}"] = ",".join(d.get("attributes") or [])
        for x in (m.get("structure") or {}).get("measures") or []:
            idx[f"model {mn} | measure | {x['name']}"] = x.get("type")
        for v in m.get("versions") or []:
            idx[f"model {mn} | version | {v}"] = "1"
    for s in intl.get("stories") or []:
        for pg in s.get("pages") or []:
            base = f"{s['name']} | {'dialog' if pg['role'] == 'popup' else 'page'} | {pg['title']}"
            idx[base] = f"{pg['widgets']} widgets"
            for c in pg.get("controls") or []:
                idx[f"{base} | {c['kind']} {c.get('name')}"] = f"label={c.get('label')}; " + " | ".join(c.get("actions") or [])
            for b in pg.get("dialogButtons") or []:
                idx[f"{base} | dialog button {b.get('id')}"] = (f"label={b.get('label')}; closes={b.get('closes')}; "
                                                                + "; ".join(b.get("actions") or []))
        for h in (s.get("eventHandlers") or []) + (s.get("scriptFunctions") or []):
            idx[f"{s['name']} | script | {h['object']}.{h.get('function') or h.get('event')}"] = \
                f"{h['lines']} lines #{h.get('hash') or short_hash(h.get('code'))}"
        for c in s.get("calculations") or []:
            idx[f"{s['name']} | calculation | {c['name']}"] = c.get("formula")
    for d in intl.get("dataActions") or []:
        for j, x in enumerate(d["steps"]):
            idx[f"data action {d['name']} | step {j + 1} {x['name']}"] = f"{x['type']} #{x.get('hash') or short_hash(x.get('script'))}"
    for m in intl.get("multiActions") or []:
        for j, t in enumerate(m["tasks"]):
            idx[f"multi action {m['name']} | step {j + 1} {t['name']}"] = f"{t.get('dataAction') or t['type']}; after={t.get('after')}"
    return idx


def render_diff(old: dict, new: dict) -> tuple:
    a, b = _index(old), _index(new)
    added = sorted(k for k in b if k not in a)
    removed = sorted(k for k in a if k not in b)
    changed = sorted(k for k in b if k in a and a[k] != b[k])
    data = {"from": old.get("runAt"), "to": new.get("runAt"), "added": added, "removed": removed,
            "changed": [{"key": k, "old": a[k], "new": b[k]} for k in changed]}
    L = [f"# Changes: {new.get('title') or (new.get('application') or {}).get('selector')}", "",
         f"From run {old.get('runAt')} ({old.get('mode')}) to run {new.get('runAt')} ({new.get('mode')}).", "",
         f"**{len(added)} added, {len(removed)} removed, {len(changed)} changed.**", ""]
    kind = lambda x: "internal" if str(x.get("mode") or "").lower().startswith("internal") else "public"  # noqa: E731
    notes = []
    if (old.get("application") or {}).get("selector") != (new.get("application") or {}).get("selector"):
        notes.append("the two runs used different selections; 'removed' may only mean 'not selected'")
    for nm, x in (("older", old), ("newer", new)):
        bad = [c for c in x.get("checks") or [] if not str(c.get("status")).startswith("2")]
        errs = [st["name"] for st in (x.get("internal") or {}).get("stories") or [] if st.get("error")]
        if bad or errs:
            notes.append(f"the {nm} run is incomplete ({len(bad)} failed calls, {len(errs)} unreadable stories); "
                         "'removed' entries may only mean 'not read'")
    data["notes"] = notes
    if kind(old) != kind(new):
        L += ["> Note: the two runs used different modes; differences in internal content are expected.", ""]
    L += [f"> Note: {n}." for n in notes] + ([""] if notes else [])
    L += ["Source tag for every entry: [C] = derived from comparing the two runs' facts.json.", ""]
    for t, items in (("Added", added), ("Removed", removed)):
        L += [f"## {t}", ""] + ([f"- [C] {k}" for k in items] or ["- none"]) + [""]
    L += ["## Changed", ""]
    L += [f"- [C] {k}\n  - before: {a[k]}\n  - after: {b[k]}" for k in changed] or ["- none"]
    L.append("")
    return "\n".join(L), data


# ============================================================================================ writer
def write_outputs(out: Path, facts: dict, manifest: dict, s: dict) -> list:
    out.mkdir(parents=True, exist_ok=True)
    facts, manifest = mask(facts, manifest, s)
    if not s.get("show_people"):
        facts = json.loads(json.dumps(facts))
        for x in ((facts.get("application") or {}).get("stories") or []) + \
                 ((facts.get("application") or {}).get("objects") or []):
            for k in ("createdBy", "changedBy", "modifiedBy"):
                x.pop(k, None)
    if (s.get("mask_tenant") or not s.get("include_code", True)) and (out / "raw").is_dir():
        print(f"WARNING: {out / 'raw'} exists and is NOT masked/stripped - do not share it (use a fresh --out)")
    if not s.get("include_code", True):
        facts = json.loads(json.dumps(facts))
        for st in (facts.get("internal") or {}).get("stories") or []:
            for h in (st.get("eventHandlers") or []) + (st.get("scriptFunctions") or []):
                h.pop("code", None)
        for d in (facts.get("internal") or {}).get("dataActions") or []:
            for x in d.get("steps") or []:
                x.pop("script", None)
    fm = s["formats"]
    written = []

    def w(name, text):
        (out / name).write_text(text, encoding="utf-8")
        written.append(name)
    w("manifest.json", json.dumps(manifest, indent=1, ensure_ascii=False))
    if "json" in fm:
        w("facts.json", json.dumps(facts, indent=1, ensure_ascii=False))
    if "html" in fm:
        w("report.html", render_html(facts, manifest))
    if "pack" in fm:
        w("userdoc_pack.md", render_userdoc_pack(facts))
    if "techdoc" in fm:
        w("techdoc_skeleton.md", render_techdoc(facts, manifest))
    if "mermaid" in fm:
        w("graph.mmd", render_mermaid(facts))
    if "csv" in fm:
        (out / "objects.csv").write_text(render_csv(facts), encoding="utf-8", newline="")
        written.append("objects.csv")
    return written


# ============================================================================================ demo
def demo_facts() -> tuple:
    """Synthetic application to preview all outputs without a tenant. Every name is made up."""
    t = "2026-01-15 09:30"
    models = [{"id": "DEMO_M_SALES", "name": "DEMO_SALES_PLAN", "versions": ["public.Actual", "public.Plan", "public.Forecast"],
               "structure": {"dimensions": [{"name": "Version", "type": "Edm.String"}, {"name": "Date", "type": "Edm.String"},
                                            {"name": "Product", "type": "Edm.String", "attributes": ["Category", "Brand"]},
                                            {"name": "Region", "type": "Edm.String", "attributes": ["Country", "Manager_Role"]},
                                            {"name": "Account", "type": "Edm.String"}],
                             "measures": [{"name": "Amount", "type": "Edm.Decimal"}, {"name": "Quantity", "type": "Edm.Decimal"}],
                             "hierarchySets": ["Product", "Region"]}},
              {"id": "DEMO_M_PRICE", "name": "DEMO_PRICE", "versions": ["public.Plan"],
               "structure": {"dimensions": [{"name": "Version", "type": "Edm.String"}, {"name": "Product", "type": "Edm.String"}],
                             "measures": [{"name": "Price", "type": "Edm.Decimal"}], "hierarchySets": []}}]
    objs = [{"name": n, "type": ty, "subtype": "", "description": d, "modified": t, "objectId": f"{ty}:t.0:{h * 32}",
             "folderType": "PUBLIC"} for n, ty, d, h in [
        ("DEMO_DA_COPY_ACTUALS", "PLANNINGSEQUENCE", "Copy actuals into the plan version", "A"),
        ("DEMO_DA_VALUE", "PLANNINGSEQUENCE", "Amount = Quantity x Price", "B"),
        ("DEMO_DA_ALLOCATE", "PLANNINGSEQUENCE", "Allocate regional overhead by quantity", "C"),
        ("DEMO_MA_PLAN_RUN", "MULTIACTIONS", "Full plan run", "D")]]
    btn = lambda kind, name, label, acts, models_=(): {"kind": kind, "name": name, "label": label, "events": ["onClick"],  # noqa: E731
                                                       "actions": acts, "models": list(models_)}
    planning = {"id": "S1", "name": "DEMO_Sales_Planning", "stats": {}, "calculations": [
        {"name": "Plan vs. Actual %", "type": "calculatedMeasure", "formula": "([Plan]-[Actual])/[Actual]", "restricted": False},
        {"name": "Amount Plan", "type": "restrictedMeasure", "formula": None, "restricted": True}],
        "pages": [
            {"title": "Overview", "scriptName": "Page_Overview", "role": "page", "hidden": False, "widgets": 14,
             "widgetClasses": {"VizWidget": 3, "TextWidget": 5}, "pageEvents": ["onActive"], "models": ["DEMO_SALES_PLAN"],
             "texts": ["Sales planning", "Select a region to start"], "pageActions": ["onActive: refreshes data"],
             "dialogButtons": [],
             "controls": [btn("Dropdown", "dd_Region", "Region", ["onSelect: filters by Region; refreshes data"]),
                          btn("Button", "bt_Plan", "Start planning", ['onClick: navigates to page "Plan entry"']),
                          {"kind": "Chart", "name": "ch_Trend", "label": "Amount by month", "events": [], "actions": [],
                           "models": ["DEMO_SALES_PLAN"]}]},
            {"title": "Plan entry", "scriptName": "Page_Entry", "role": "page", "hidden": False, "widgets": 22,
             "widgetClasses": {"TableWidget": 1, "ButtonWidget": 4}, "pageEvents": [], "models": ["DEMO_SALES_PLAN", "DEMO_PRICE"],
             "texts": ["Enter quantities per product and month"], "pageActions": [], "dialogButtons": [],
             "controls": [{"kind": "Table", "name": "tb_Entry", "label": "Quantities", "events": [], "actions": [],
                           "models": ["DEMO_SALES_PLAN"]},
                          btn("Button", "bt_Copy", "Copy actuals", ['onClick: opens dialog "Copy actuals"']),
                          btn("Button", "bt_Value", "Calculate values", ["onClick: runs data action DEMO_DA_VALUE; refreshes data"]),
                          btn("Button", "bt_Publish", "Save", ['onClick: opens dialog "Confirm save"'])]},
            {"title": "Copy actuals", "scriptName": "Popup_Copy", "role": "popup", "hidden": False, "widgets": 4,
             "widgetClasses": {"DropdownWidget": 1}, "pageEvents": ["onButtonClick"], "models": [],
             "texts": ["Copies actuals of the selected year into the plan version"], "pageActions": [],
             "dialogButtons": [{"id": "ok", "label": "Copy", "closes": False, "emphasized": True,
                                "actions": ["runs data action DEMO_DA_COPY_ACTUALS", 'shows message "Actuals copied"']},
                               {"id": "cancel", "label": "Cancel", "closes": True, "emphasized": False, "actions": []}],
             "controls": [btn("Dropdown", "dd_Year", "Source year", [])]},
            {"title": "Confirm save", "scriptName": "Popup_Save", "role": "popup", "hidden": False, "widgets": 2,
             "widgetClasses": {"TextWidget": 1}, "pageEvents": ["onButtonClick"], "models": [],
             "texts": ["Save and publish your plan?"], "pageActions": [],
             "dialogButtons": [{"id": "ok", "label": "Save", "closes": False, "emphasized": True,
                                "actions": ["runs multi action DEMO_MA_PLAN_RUN", "publishes a planning version"]},
                               {"id": "cancel", "label": "Cancel", "closes": True, "emphasized": False, "actions": []}],
             "controls": []}],
        "eventHandlers": [{"object": "bt_Value", "event": "onClick", "lines": 6, "hash": "a1",
                           "code": "DA_Value.execute();\nTable_Entry.getDataSource().refreshData();"}],
        "scriptFunctions": [{"object": "Helpers", "function": "applyRegion", "lines": 12, "hash": "b2",
                             "code": "// sets the region filter on all widgets\n"}],
        "planningTriggers": [{"name": "DA_Value", "kind": "Data action trigger", "ref": objs[1]["objectId"], "autoPublish": False}],
        "usedScriptApi": ["Application.showMessage", "Table.getDataSource.refreshData", "Dropdown.getSelectedKey"],
        "globalVars": [{"name": "gv_Region", "type": "string", "description": "selected region"}],
        "settings": {"navigation": "tabs", "bookmarks": 0, "timers": []},
        "hotspots": [{"where": "Helpers.applyRegion", "lines": 12}, {"where": "bt_Value.onClick", "lines": 6}]}
    planning["stats"] = {"pages": 2, "dialogs": 2, "widgets": 42, "controlsWithEffect": 5, "eventHandlers": 6,
                         "scriptFunctions": 1, "scriptLines": 18, "calculations": 2, "globalVars": 1, "planningTriggers": 1}
    dash = {"id": "S2", "name": "DEMO_Sales_Dashboard", "calculations": [], "eventHandlers": [], "scriptFunctions": [],
            "planningTriggers": [], "usedScriptApi": [], "globalVars": [], "settings": {"navigation": "tabs"}, "hotspots": [],
            "stats": {"pages": 1, "dialogs": 0, "widgets": 9, "controlsWithEffect": 1, "eventHandlers": 1, "scriptFunctions": 0,
                      "scriptLines": 2, "calculations": 0, "globalVars": 0, "planningTriggers": 0},
            "pages": [{"title": "Plan vs. actual", "scriptName": "Page_Main", "role": "page", "hidden": False, "widgets": 9,
                       "widgetClasses": {"VizWidget": 4}, "pageEvents": [], "models": ["DEMO_SALES_PLAN"],
                       "texts": ["Plan vs. actual by region"], "pageActions": [], "dialogButtons": [],
                       "controls": [btn("Dropdown", "dd_Version", "Version", ["onSelect: filters by Version"])]}]}
    facts = {"schema": SCHEMA, "tool": f"sac_app_inventory {VERSION}", "tenant": "demo.example.invalid", "runAt": now(),
             "mode": "internal", "modeText": "DEMO (synthetic data, no tenant)", "title": "DEMO: Sales planning",
             "tokens": {"technical": True, "user": True},
             "tenantInventory": {"stories": 120, "storiesByLastChangeYear": {"2024": 30, "2025": 50, "2026": 40},
                                 "storiesWithPlanningModel": 35, "storiesWithoutModel": 12, "liveModelUsesBySystem": {},
                                 "folders": 40, "models": 60, "exportProviders": 45, "storiesWithIndexedPages": 4},
             "application": {"selector": "prefix DEMO_", "objectsNote": None, "objects": objs, "models": models,
                             "stories": [{"id": "S1", "name": "DEMO_Sales_Planning", "description": "Plan quantities and values",
                                          "folderPath": "Public / Sales", "changed": t, "created": t, "isValid": True,
                                          "queryValidationIssues": [], "indexedPages": [],
                                          "models": [{"id": "DEMO_M_SALES", "name": "DEMO_SALES_PLAN", "isPlanning": True},
                                                     {"id": "DEMO_M_PRICE", "name": "DEMO_PRICE", "isPlanning": True}]},
                                         {"id": "S2", "name": "DEMO_Sales_Dashboard", "description": "Read-only dashboard",
                                          "folderPath": "Public / Sales", "changed": t, "created": t, "isValid": True,
                                          "queryValidationIssues": [], "indexedPages": [],
                                          "models": [{"id": "DEMO_M_SALES", "name": "DEMO_SALES_PLAN", "isPlanning": True}]}]},
             "internal": {"stories": [planning, dash],
                          "dataActions": [{"name": "DEMO_DA_COPY_ACTUALS", "objectId": objs[0]["objectId"], "defaultModelName": "DEMO_SALES_PLAN",
                                           "description": objs[0]["description"], "parameters": [],
                                           "steps": [{"name": "Copy actual to plan", "type": "COPY", "lines": 0}]},
                                          {"name": "DEMO_DA_VALUE", "objectId": objs[1]["objectId"], "defaultModelName": "DEMO_SALES_PLAN",
                                           "description": objs[1]["description"], "parameters": [],
                                           "steps": [{"name": "Amount = Quantity x Price", "type": "ADVANCED_FORMULA", "lines": 5,
                                                      "script": "MEMBERSET [d/Version] = \"public.Plan\"\nDATA([d/Account]=\"Amount\") =\n"
                                                                "  RESULTLOOKUP([d/Account]=\"Quantity\") *\n  LINK([DEMO_PRICE], [d/Account]=\"Price\")"}]},
                                          {"name": "DEMO_DA_ALLOCATE", "objectId": objs[2]["objectId"], "defaultModelName": "DEMO_SALES_PLAN",
                                           "description": objs[2]["description"], "parameters": [],
                                           "steps": [{"name": "Allocate overhead", "type": "ALLOCATION", "lines": 0}]}],
                          "multiActions": [{"name": "DEMO_MA_PLAN_RUN", "objectId": objs[3]["objectId"], "description": "Full plan run",
                                            "tasks": [{"name": "Value", "type": "DataActionTask", "dataActionRef": objs[1]["objectId"]},
                                                      {"name": "Allocate", "type": "DataActionTask", "dataActionRef": objs[2]["objectId"]},
                                                      {"name": "Publish", "type": "PublishTask"}]}]},
             "checks": [{"area": "Content", "what": "stories?include=models", "status": 200, "token": "technical",
                         "bytes": 0, "path": "/api/v1/stories?include=models"}]}
    manifest = {"tool": facts["tool"], "tenant": facts["tenant"], "runAt": facts["runAt"], "mode": "demo",
                "calls": [], "writeCalls": 0, "internalReadCalls": 0, "files": {}}
    return facts, manifest


# ============================================================================================ selftest
def selftest() -> None:
    c = Client("example.invalid", 0, internal=False)
    for path in ("/sap/fpa/services/rest/epm/contentlib", "/api/v1/dataexport/providers/sac/X/FactData",
                 "/api/v1/stories/ABC", "/api/v1/filerepository/transfer/Resources", "/api/v1/dataimport/models/X/factData"):
        try:
            c._check_get(path)
            raise SystemExit(f"selftest FAILED: {path} was allowed")
        except PolicyViolation:
            pass
    for svc, act in (("contentlib", "getContent"), ("contentlib", "updateContent")):
        try:
            c.internal_post(svc, act, {}, "x")
            raise SystemExit("selftest FAILED: internal call allowed while internal mode is off")
        except PolicyViolation:
            pass
    ci = Client("example.invalid", 0, internal=True)
    for svc, act in (("contentlib", "updateContent"), ("contentlib", "startEdit"), ("objectmgr", "callFunction"),
                     ("objectmgr", "deleteObject")):
        try:
            ci.internal_post(svc, act, {}, "x")
            raise SystemExit(f"selftest FAILED: {svc}.{act} allowed")
        except PolicyViolation:
            pass
    assert not any(hasattr(c, m) for m in ("post", "put", "patch", "delete"))
    f, man = demo_facts()
    postprocess(f)
    assert render_html(f, man) and render_userdoc_pack(f) and render_techdoc(f, man) and render_mermaid(f) and render_csv(f)
    assert any(ed["label"] == "runs" for ed in f["graph"]["edges"]), "graph: no 'runs' edge"
    g = json.loads(json.dumps(f))
    g["internal"]["stories"][0]["pages"][0]["title"] = None
    g["application"]["stories"][0]["indexedPages"] = [{"name": None}]
    g["application"]["objects"][0]["name"] = "=HYPERLINK(1)"
    postprocess(g)
    assert render_html(g, man) and render_userdoc_pack(g) and "'=HYPERLINK" in render_csv(g)
    pub = json.loads(json.dumps(f))
    pub["internal"] = None
    postprocess(pub)
    assert render_html(pub, man) and render_userdoc_pack(pub) and render_techdoc(pub, man)
    for bad_host in ("x.example/a?b", "user@x", "x/../y"):
        assert not RX_HOST.match(bad_host), bad_host
    txt, data = render_diff(f, f)
    assert not (data["added"] or data["removed"] or data["changed"]), "diff of identical runs is not empty"
    print("selftest OK: write verbs, fact data and internal endpoints (when off) are refused before sending; "
          "all renderers work on the demo data")


# ============================================================================================ main
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_argument_group("files")
    g.add_argument("--config", help="INI file with settings (default: sac_app_inventory.ini next to the script)")
    g.add_argument("--env-file", help="KEY=VALUE file with credentials (default: sac_app_inventory.env next to the script)")
    g.add_argument("--write-config", metavar="PATH", help="write a commented settings template and exit")
    g = ap.add_argument_group("tenant")
    g.add_argument("--host", help="tenant host, e.g. <tenant>.<region>.hcs.cloud.sap")
    g.add_argument("--token-url", dest="token_url", help="OAuth token endpoint")
    g.add_argument("--authorize-url", dest="authorize_url", help="OAuth authorize endpoint (default derived)")
    g = ap.add_argument_group("selection (what is 'the application')")
    g.add_argument("--prefix", help="name prefix of all objects of the application, e.g. DEMO_")
    g.add_argument("--regex", help="regular expression on the object name (instead of --prefix)")
    g.add_argument("--exclude", help="regex: leave out matching objects, e.g. 'TMP|TEST|COPY'")
    g.add_argument("--folder", help="only stories whose folder path contains this text")
    g.add_argument("--stories", help="explicit story names or IDs, comma-separated")
    g.add_argument("--no-follow", dest="follow_references", action="store_const", const=False,
                   help="internal mode: do not read referenced data/multi actions outside the selection")
    g = ap.add_argument_group("run")
    g.add_argument("--internal", choices=["off", "on"], help="on = also read definitions over INTERNAL endpoints")
    g.add_argument("--accept-internal-risk", dest="accept_internal_risk", action="store_const", const=True,
                   help="required together with --internal on")
    g.add_argument("--login", action="store_const", const=True, help="interactive browser login for the user token")
    g.add_argument("--port", type=int, help="local redirect port for --login (default 8080)")
    g.add_argument("--user-token", dest="user_token", choices=["auto", "off"], help="off = technical token only")
    g.add_argument("--full-filerepo", dest="full_filerepo", action="store_const", const=True,
                   help="list the whole file repository for tenant statistics (slow)")
    g.add_argument("--max-pages", dest="max_pages", type=int)
    g.add_argument("--min-interval", dest="min_interval", type=float, help="seconds between calls (default 0.5)")
    g = ap.add_argument_group("output")
    g.add_argument("--out", help="output folder")
    g.add_argument("--title", help="report title")
    g.add_argument("--formats", help="comma list: html,json,pack,techdoc,mermaid,csv")
    g.add_argument("--no-raw", dest="keep_raw", action="store_const", const=False, help="do not keep raw responses")
    g.add_argument("--no-code", dest="include_code", action="store_const", const=False,
                   help="leave script code out of report.html and facts.json")
    g.add_argument("--show-people", dest="show_people", action="store_const", const=True,
                   help="include user IDs (created/changed by)")
    g.add_argument("--mask-tenant", dest="mask_tenant", action="store_const", const=True,
                   help="replace the tenant host by <tenant> in all outputs")
    g = ap.add_argument_group("offline")
    g.add_argument("--demo", action="store_true", help="write all outputs from a synthetic application (no tenant)")
    g.add_argument("--rebuild", metavar="DIR", help="re-render outputs from DIR/facts.json without calling the tenant")
    g.add_argument("--diff", metavar="OLD_DIR", help="compare with an older run and write changes.md / changes.json")
    g.add_argument("--selftest", action="store_true", help="check the safety net and renderers, no network")
    ap.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    return ap


def main() -> None:
    a = build_parser().parse_args()
    if a.selftest:
        selftest()
        return
    if a.write_config:
        p = Path(a.write_config)
        if p.exists():
            raise SystemExit(f"{p} exists - not overwritten")
        p.write_text(CONFIG_TEMPLATE, encoding="utf-8")
        print(f"template written: {p}")
        return
    envf = load_env_file(a.env_file)
    if envf:
        print(f"[env] credentials loaded from {envf} (values not shown)")
    s = load_settings(a)
    if s["_config"]:
        print(f"[config] settings from {s['_config']}")
    if a.demo:
        out = Path(a.out or "out_demo")  # demo never writes into the configured live output folder
        facts, man = demo_facts()
        postprocess(facts)
        written = write_outputs(out, facts, man, s)
        print(f"demo outputs: {', '.join(written)} -> {out / 'report.html'}")
    elif a.rebuild:
        src = Path(a.rebuild)
        facts = json.loads((src / "facts.json").read_text(encoding="utf-8"))
        man = json.loads((src / "manifest.json").read_text(encoding="utf-8")) if (src / "manifest.json").is_file() \
            else {"calls": [], "writeCalls": "unknown (no manifest)"}
        man.setdefault("writeCalls", man.get("writes", "unknown"))
        facts.setdefault("modeText", facts.get("mode"))
        postprocess(facts)
        out = Path(a.out) if a.out else src
        written = write_outputs(out, facts, man, s)
        print(f"rebuilt from {src / 'facts.json'}: {', '.join(written)}")
    else:
        if s["internal"] == "on":
            print("\n" + "!" * 100 + "\n" + INTERNAL_WARNING + "\n" + "!" * 100 + "\n")
            if not s["accept_internal_risk"]:
                raise SystemExit("internal mode needs --accept-internal-risk on the command line (every run)")
        r = Run(s)
        print(f"tenant {s['host']} | mode {r.facts['modeText']} | tokens technical={bool(r.tt)} user={bool(r.ut)}")
        r.inventory()
        ti = r.facts["tenantInventory"]
        print(f"      {ti['stories']} stories, {ti['models']} models in the tenant")
        r.drill()
        app = r.facts["application"]
        print(f"      application: {len(app['stories'])} stories, {len(app['objects'])} objects, {len(app['models'])} models")
        if not app["stories"]:
            print("      WARNING: no story matched the selection")
        r.internal()
        r.write()
        out, facts = r.out, r.facts
        bad = [c for c in r.checks if not str(c["status"]).startswith("2")]
        wc = sum(1 for x in r.c.log if x["method"] != "GET" and "INTERNAL" not in x["api"])
        print(f"{len(r.c.log)} calls, {len(bad)} not OK, write calls: {wc} -> {out}")
    if a.diff:
        old = json.loads((Path(a.diff) / "facts.json").read_text(encoding="utf-8"))
        postprocess(old)
        if s.get("mask_tenant"):
            old, _ = mask(old, {}, {**s, "mask_tenant": True})
            facts, _ = mask(facts, {}, {**s, "mask_tenant": True})
        md, data = render_diff(old, facts)
        (out / "changes.md").write_text(md, encoding="utf-8")
        (out / "changes.json").write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"diff vs {a.diff}: {len(data['added'])} added, {len(data['removed'])} removed, "
              f"{len(data['changed'])} changed -> {out / 'changes.md'}")


if __name__ == "__main__":
    main()
