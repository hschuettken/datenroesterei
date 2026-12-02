#!/usr/bin/env python3
"""sac_publish.py - turn the Markdown written by an AI agent into presentable PDF and PowerPoint files.

The agent writes content (Markdown). This script owns the layout, so every document gets the same calm,
consistent design instead of whatever the agent improvises. Deterministic, offline, no AI inside.

  doc     Markdown -> print-ready HTML -> PDF (cover page, contents, running header, page numbers)
  slides  Markdown slides -> HTML deck -> PDF (16:9) and an editable .pptx (needs python-pptx)
  check   look for typical AI filler phrases and layout problems before you publish

Examples:
  python sac_publish.py doc docs/USER-GUIDE.md
  python sac_publish.py doc docs/training/CHEAT-SHEET.md --layout compact
  python sac_publish.py slides docs/training/SLIDES.md --pptx-template inputs/templates/corporate.pptx
  python sac_publish.py check docs/

PDF needs Microsoft Edge, Google Chrome or Chromium (found automatically; or SAC_PUBLISH_BROWSER=<path>).
PPTX needs python-pptx (pip install python-pptx); without it, the deck is still produced as PDF.
Options can also live in the [publish] section of sac_app_inventory.ini (see --help).

Provided as is, without warranty of any kind. MIT licence.
"""
from __future__ import annotations

import argparse
import configparser
import html
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

VERSION = "0.1.0"
SCRIPT_DIR = Path(__file__).resolve().parent

DEFAULTS = {
    "accent": "#1f5f8b", "font": "", "logo": "", "label": "", "tags": "subtle", "lang": "en",
    "pptx_template": "", "browser": "", "paper": "A4",
}
TAG_RX = re.compile(r"\[(F|I|U|C|[HSD]:[^\]\n]{1,80})\]")
FILLER = [  # phrases that make a document read like generated filler
    r"\bin today'?s (fast-paced|dynamic|ever-changing)", r"\bseamless(ly)?\b", r"\bunlock(s|ing)?\b",
    r"\bempower(s|ing)?\b", r"\bleverag(e|es|ing)\b", r"\brobust\b", r"\bgame[- ]chang", r"\bcutting[- ]edge\b",
    r"\bdelve\b", r"\bplethora\b", r"\bstreamlin(e|es|ed|ing)\b", r"\bsynerg", r"\bholistic\b",
    r"\bit is (important|worth) (to note|noting)\b", r"\bin conclusion\b", r"\bnavigate the\b",
    r"\belevate\b", r"\brevolutioni[sz]e", r"\bharness(es|ing)? the power\b", r"\bjourney\b",
    r"\bworld[- ]class\b", r"\bstate[- ]of[- ]the[- ]art\b", r"\bbest[- ]in[- ]class\b",
]
EMOJI_RX = re.compile("[\U0001F300-\U0001FAFF☀-➿\U0001F000-\U0001F2FF]")


# ============================================================================================ settings
def settings(a) -> dict:
    s = dict(DEFAULTS)
    cfg = Path(a.config) if a.config else SCRIPT_DIR / "sac_app_inventory.ini"
    if cfg.is_file():
        cp = configparser.ConfigParser(inline_comment_prefixes=(";", "#"), interpolation=None)
        cp.read(cfg, encoding="utf-8")
        if cp.has_section("publish"):
            for k in DEFAULTS:
                if cp.has_option("publish", k) and cp.get("publish", k).strip():
                    s[k] = cp.get("publish", k).strip()
    for k in DEFAULTS:
        v = getattr(a, k, None)
        if v:
            s[k] = v
    if os.environ.get("SAC_PUBLISH_BROWSER") and not s["browser"]:
        s["browser"] = os.environ["SAC_PUBLISH_BROWSER"]
    if not re.match(r"^#[0-9a-fA-F]{6}$", s["accent"]):
        raise SystemExit("accent must be a colour like #1f5f8b")
    if s["tags"] not in ("subtle", "show", "hide"):
        raise SystemExit("tags must be subtle, show or hide")
    return s


# ============================================================================================ markdown
def front_matter(md: str):
    meta = {}
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", md, re.S)
    if m and all(":" in ln or not ln.strip() for ln in m.group(1).splitlines()):
        for ln in m.group(1).splitlines():
            if ":" in ln:
                k, v = ln.split(":", 1)
                meta[k.strip().lower()] = v.strip().strip('"')
        md = md[m.end():]
    return meta, md


def slug(t: str, used: set) -> str:
    b = re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-") or "s"
    s, i = b, 2
    while s in used:
        s, i = f"{b}-{i}", i + 1
    used.add(s)
    return s


def inline(t: str, tags: str) -> str:
    codes: list = []

    def keep(m):
        codes.append(m.group(1))
        return f"\x00{len(codes) - 1}\x00"
    t = re.sub(r"`([^`]+)`", keep, t)
    t = html.escape(t, quote=False)
    t = re.sub(r"!\[([^\]]*)\]\(([^)\s]+)\)", lambda m: f'<img src="{html.escape(m.group(2))}" alt="{m.group(1)}">', t)
    t = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", lambda m: f'<a href="{html.escape(m.group(2))}">{m.group(1)}</a>', t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", t)
    t = re.sub(r"(?<![\w_])_(?!\s)(.+?)(?<!\s)_(?![\w_])", r"<em>\1</em>", t)
    if tags == "hide":
        t = TAG_RX.sub("", t)
        t = t.replace("(derived)", "")
    else:
        t = TAG_RX.sub(lambda m: f'<span class="src">{html.escape(m.group(1))}</span>', t)
        t = t.replace("(derived)", '<span class="derived">derived</span>')
    t = re.sub(r"\x00(\d+)\x00", lambda m: f"<code>{html.escape(codes[int(m.group(1))])}</code>", t)
    return re.sub(r"[ \t]+$", "", t)


CALLOUTS = {"note": "note", "tip": "note", "info": "note", "warning": "warn", "caution": "warn",
            "important": "warn", "open point": "open", "open points": "open", "todo": "open"}


def md_blocks(md: str, tags: str, heads: list, used: set) -> str:
    """Small, predictable Markdown subset: headings, paragraphs, nested lists, tables, code, quotes/callouts,
    figures, rules. Unknown constructs fall back to paragraphs."""
    L = md.splitlines()
    out, para, i = [], [], 0

    def flush():
        if para:
            out.append("<p>" + inline(" ".join(x.strip() for x in para), tags) + "</p>")
            para.clear()
    while i < len(L):
        ln = L[i]
        s = ln.strip()
        if s.startswith("```"):
            flush()
            j = i + 1
            while j < len(L) and not L[j].strip().startswith("```"):
                j += 1
            out.append("<pre><code>" + html.escape("\n".join(L[i + 1:j])) + "</code></pre>")
            i = j + 1
            continue
        if s.startswith("<!--"):
            flush()
            while i < len(L) and "-->" not in L[i]:
                i += 1
            i += 1
            continue
        if not s:
            flush()
            i += 1
            continue
        m = re.match(r"^(#{1,6})\s+(.*?)\s*#*$", s)
        if m:
            flush()
            lvl, txt = len(m.group(1)), m.group(2)
            sid = slug(TAG_RX.sub("", txt), used)
            heads.append((lvl, TAG_RX.sub("", txt).strip(), sid))
            out.append(f'<h{lvl} id="{sid}">{inline(txt, tags)}</h{lvl}>')
            i += 1
            continue
        if re.match(r"^(-{3,}|\*{3,}|_{3,})$", s):
            flush()
            out.append("<hr>")
            i += 1
            continue
        if s.startswith("|") and i + 1 < len(L) and re.match(r"^\|?\s*:?-{2,}", L[i + 1].strip()):
            flush()
            rows = []
            j = i
            while j < len(L) and L[j].strip().startswith("|"):
                if j != i + 1:
                    rows.append([c.strip() for c in L[j].strip().strip("|").split("|")])
                j += 1
            aligns = [("right" if c.strip().endswith(":") and not c.strip().startswith(":") else
                       "center" if c.strip().startswith(":") and c.strip().endswith(":") else "")
                      for c in L[i + 1].strip().strip("|").split("|")]
            h = "".join(f"<th>{inline(c, tags)}</th>" for c in rows[0])
            b = "".join("<tr>" + "".join(
                f'<td{" class=" + aligns[k] if k < len(aligns) and aligns[k] else ""}>{inline(c, tags)}</td>'
                for k, c in enumerate(r)) + "</tr>" for r in rows[1:])
            out.append(f"<table><thead><tr>{h}</tr></thead><tbody>{b}</tbody></table>")
            i = j
            continue
        if s.startswith(">"):
            flush()
            q = []
            while i < len(L) and L[i].strip().startswith(">"):
                q.append(re.sub(r"^\s*>\s?", "", L[i]))
                i += 1
            first = q[0] if q else ""
            m2 = re.match(r"^\*\*([A-Za-z ]+?)[.:]?\*\*[.:]?\s*", first) or re.match(r"^\[!(\w+)\]\s*", first)
            kind = CALLOUTS.get(m2.group(1).strip().lower()) if m2 else None
            label = m2.group(1).strip().capitalize() if m2 and kind else ""
            if kind:
                q[0] = first[m2.end():]
            body = md_blocks("\n".join(q), tags, [], used)
            out.append(f'<aside class="callout {kind}"><b>{html.escape(label)}</b>{body}</aside>' if kind
                       else f"<blockquote>{body}</blockquote>")
            continue
        m = re.match(r"^!\[([^\]]*)\]\(([^)\s]+)\)$", s)
        if m:
            flush()
            cap = inline(m.group(1), tags)
            out.append(f'<figure><img src="{html.escape(m.group(2))}" alt="{html.escape(m.group(1))}">'
                       + (f"<figcaption>{cap}</figcaption>" if m.group(1) else "") + "</figure>")
            i += 1
            continue
        if re.match(r"^\s*([-*+]|\d+[.)])\s+", ln):
            flush()
            j = i
            items = []
            while j < len(L) and (re.match(r"^\s*([-*+]|\d+[.)])\s+", L[j]) or
                                  (L[j].startswith("  ") and L[j].strip() and items)):
                mm = re.match(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$", L[j])
                if mm:
                    items.append([len(mm.group(1).replace("\t", "    ")), "ol" if mm.group(2)[0].isdigit() else "ul",
                                  mm.group(3)])
                else:
                    items[-1][2] += " " + L[j].strip()
                j += 1
            out.append(render_list(items, tags))
            i = j
            continue
        para.append(ln)
        i += 1
    flush()
    return "\n".join(out)


def render_list(items: list, tags: str) -> str:
    out, stack = [], []  # stack of (indent, tag)
    for ind, tag, text in items:
        while stack and ind < stack[-1][0]:
            out.append(f"</li></{stack.pop()[1]}>")
        if not stack or ind > stack[-1][0]:
            out.append(f"<{tag}>")
            stack.append((ind, tag))
        else:
            out.append("</li>")
        m = re.match(r"^\[( |x|X)\]\s+(.*)$", text)
        if m:
            text = ("&#9745; " if m.group(1).lower() == "x" else "&#9744; ") + m.group(2)
        out.append("<li>" + inline(text, tags))
    while stack:
        out.append(f"</li></{stack.pop()[1]}>")
    return "".join(out)


# ============================================================================================ document
DOC_CSS = """
:root{--accent:%(accent)s;--ink:#1d2430;--mut:#5d6878;--line:#dfe3ea;--soft:#f4f6f9}
*{box-sizing:border-box}
html{font-family:%(font)s;color:var(--ink);font-size:10.5pt;line-height:1.5;-webkit-print-color-adjust:exact;print-color-adjust:exact}
body{margin:0;background:#fff}
@page{size:%(paper)s;margin:24mm 19mm 22mm 21mm;
 @top-left{content:"%(title_css)s";font:8pt %(font)s;color:#7a8494}
 @top-right{content:"%(label_css)s";font:8pt %(font)s;color:#7a8494}
 @bottom-right{content:counter(page) " / " counter(pages);font:8pt %(font)s;color:#7a8494}}
@page cover{margin:0;@top-left{content:none}@top-right{content:none}@bottom-right{content:none}}
.cover{page:cover;height:297mm;padding:38mm 24mm 24mm 30mm;position:relative;break-after:page;border-left:9mm solid var(--accent)}
.cover .kind{font-size:10pt;letter-spacing:.14em;text-transform:uppercase;color:var(--accent);font-weight:600}
.cover h1{font-size:30pt;line-height:1.15;margin:10mm 0 4mm;font-weight:650;max-width:150mm;border:0}
.cover .sub{font-size:14pt;color:var(--mut);max-width:150mm}
.cover table.meta{position:absolute;bottom:30mm;left:30mm;width:auto;border:0;font-size:9.5pt}
.cover table.meta td{border:0;padding:1.2mm 8mm 1.2mm 0;background:none}
.cover table.meta td:first-child{color:var(--mut)}
.cover .logo{position:absolute;top:22mm;right:22mm;max-height:16mm;max-width:50mm}
.cover .label{position:absolute;bottom:16mm;left:30mm;font-size:8.5pt;color:var(--mut)}
nav.toc{margin-bottom:10mm}nav.toc.long{break-after:page}
nav.toc h2{border:0;margin-top:0}
nav.toc ol{list-style:none;padding:0;margin:0}
nav.toc li{display:flex;gap:4mm;padding:1.6mm 0;border-bottom:1px solid var(--line)}
nav.toc li.l3{padding-left:8mm;color:var(--mut);font-size:9.5pt;border-bottom-style:dotted}
nav.toc a{color:inherit;text-decoration:none;flex:1}
nav.toc .n{color:var(--accent);min-width:9mm;font-variant-numeric:tabular-nums}
h1,h2,h3,h4{font-weight:650;line-height:1.25;break-after:avoid;page-break-after:avoid}
main>h1{font-size:20pt;margin:0 0 6mm}
h2{font-size:15pt;margin:10mm 0 3mm;padding-bottom:1.5mm;border-bottom:1.2pt solid var(--accent)}
h3{font-size:12pt;margin:7mm 0 2mm}
h4{font-size:10.5pt;margin:5mm 0 1.5mm;color:var(--mut);text-transform:uppercase;letter-spacing:.06em}
h2 .num,h3 .num{color:var(--accent);margin-right:3mm;font-variant-numeric:tabular-nums}
p{margin:0 0 2.6mm;orphans:3;widows:3}
ul,ol{margin:0 0 3mm;padding-left:6mm}li{margin:.8mm 0}
a{color:var(--accent)}
code{font-family:Consolas,"SF Mono",Menlo,monospace;font-size:9pt;background:var(--soft);padding:.2mm 1.2mm;border-radius:1mm}
pre{background:var(--soft);border:1px solid var(--line);border-radius:1.5mm;padding:3mm 4mm;font-size:8.5pt;line-height:1.4;white-space:pre-wrap;break-inside:avoid}
pre code{background:none;padding:0}
table{width:100%%;border-collapse:collapse;margin:2mm 0 5mm;font-size:9pt;break-inside:auto}
thead{display:table-header-group}tr{break-inside:avoid}
th{text-align:left;font-weight:600;color:var(--mut);font-size:8pt;text-transform:uppercase;letter-spacing:.05em;border-bottom:1.2pt solid var(--ink);padding:1.8mm 2.5mm}
td{border-bottom:1px solid var(--line);padding:1.8mm 2.5mm;vertical-align:top}
td.right{text-align:right;font-variant-numeric:tabular-nums}td.center{text-align:center}
figure{margin:4mm 0 6mm;break-inside:avoid}
figure img{max-width:100%%;max-height:120mm;border:1px solid var(--line);display:block}
figcaption{font-size:8.5pt;color:var(--mut);margin-top:1.5mm}
figcaption::before{content:"Figure " counter(fig) ". ";font-weight:600;color:var(--ink)}
main{counter-reset:fig}figure{counter-increment:fig}
img{max-width:100%%}
blockquote{margin:3mm 0;padding:0 0 0 4mm;border-left:2pt solid var(--line);color:var(--mut)}
.callout{margin:4mm 0;padding:3mm 4mm;border-left:2.5pt solid var(--accent);background:var(--soft);break-inside:avoid}
.callout>b{display:block;font-size:8pt;letter-spacing:.08em;text-transform:uppercase;color:var(--accent);margin-bottom:1mm}
.callout.warn{border-color:#b54708}.callout.warn>b{color:#b54708}
.callout.open{border-color:#7a8494;background:#fff;border:1px dashed #b9c0cb;border-left:2.5pt solid #7a8494}.callout.open>b{color:#5d6878}
.callout p:last-child{margin-bottom:0}
hr{border:0;border-top:1px solid var(--line);margin:6mm 0}
.src{font-size:6.5pt;color:#8a93a3;vertical-align:super;margin-left:.6mm;letter-spacing:.02em}
.tags-show .src{font-size:7.5pt;vertical-align:baseline;border:1px solid var(--line);border-radius:1mm;padding:0 1mm}
.derived{font-size:6.5pt;color:#8a93a3;vertical-align:super;font-style:italic;margin-left:.6mm}
.compact{font-size:8.6pt;line-height:1.35}
.compact main{columns:2;column-gap:8mm}
.compact h1{column-span:all;font-size:16pt;margin:0 0 3mm;padding-bottom:2mm;border-bottom:2pt solid var(--accent)}
.compact h2{font-size:10.5pt;margin:3mm 0 1.5mm;border-bottom-width:.8pt;break-inside:avoid}
.compact h2+*{break-before:avoid}
.compact table{font-size:8pt}.compact th,.compact td{padding:1mm 1.5mm}
.compact ul,.compact ol{padding-left:4.5mm}.compact li{margin:.3mm 0}
.compact .callout,.compact table,.compact ul{break-inside:avoid}
@media screen{body{background:#e9ecf1}.page-wrap{max-width:210mm;margin:8mm auto;background:#fff;box-shadow:0 1px 4px rgba(0,0,0,.12);padding:20mm}
.cover{height:auto;min-height:250mm;margin:-20mm -20mm 10mm}}
"""

FONT_STACK = '"Segoe UI","Helvetica Neue",Helvetica,Arial,"Liberation Sans",sans-serif'


def css_str(t: str) -> str:
    return t.replace("\\", "\\\\").replace('"', '\\"')


def render_doc(md: str, s: dict, layout: str, logo_rel: str | None) -> str:
    meta, body = front_matter(md)
    heads: list = []
    used: set = set()
    content = md_blocks(body, s["tags"], heads, used)
    h1 = next((t for lvl, t, _ in heads if lvl == 1), None)
    title = meta.get("title") or h1 or "Document"
    if h1 and layout != "compact":
        content = re.sub(r"^<h1 [^>]*>.*?</h1>\n?", "", content, count=1)  # the cover carries the title
    # chapter numbers on h2/h3 (skip when the author already numbered them)
    if layout != "compact" and meta.get("numbering", "yes").lower() != "no" and \
            not any(re.match(r"^\d", t) for lvl, t, _ in heads if lvl == 2):
        n2 = n3 = 0

        def num(m):
            nonlocal n2, n3
            if m.group(1) == "2":
                n2, n3 = n2 + 1, 0
                n = f"{n2}"
            else:
                n3 += 1
                n = f"{n2}.{n3}"
            num.map[m.group(2)] = n
            return f'<h{m.group(1)} id="{m.group(2)}"><span class="num">{n}</span>'
        num.map = {}
        content = re.sub(r'<h([23]) id="([^"]+)">', num, content)
        heads = [(lvl, t, sid, num.map.get(sid, "")) for lvl, t, sid in heads]
    else:
        heads = [(lvl, t, sid, "") for lvl, t, sid in heads]
    label = meta.get("confidential") or s["label"]
    css = DOC_CSS % {"accent": s["accent"], "font": s["font"] or FONT_STACK, "paper": s["paper"],
                     "title_css": css_str(title), "label_css": css_str(label)}
    p = [f'<!doctype html><html lang="{html.escape(meta.get("lang") or s["lang"])}"><head><meta charset="utf-8">'
         f"<title>{html.escape(title)}</title><style>{css}</style></head>"
         f'<body class="{"compact" if layout == "compact" else "doc"} tags-{s["tags"]}"><div class="page-wrap">']
    if layout != "compact":
        rows = [(k.capitalize(), meta[k]) for k in ("version", "date", "status", "audience", "owner", "application")
                if meta.get(k)]
        p.append('<section class="cover">' + (f'<img class="logo" src="{html.escape(logo_rel)}" alt="">' if logo_rel else "")
                 + f'<div class="kind">{html.escape(meta.get("doctype") or "Document")}</div>'
                 f"<h1>{html.escape(title)}</h1>"
                 + (f'<div class="sub">{html.escape(meta["subtitle"])}</div>' if meta.get("subtitle") else "")
                 + ('<table class="meta">' + "".join(f"<tr><td>{html.escape(k)}</td><td>{html.escape(v)}</td></tr>"
                                                    for k, v in rows) + "</table>" if rows else "")
                 + (f'<div class="label">{html.escape(label)}</div>' if label else "") + "</section>")
        toc = [(lvl, t, sid, n) for lvl, t, sid, n in heads if lvl in (2, 3)]
        if len([x for x in toc if x[0] == 2]) >= 3 and meta.get("toc", "yes").lower() != "no":
            p.append(f'<nav class="toc{" long" if len(toc) > 14 else ""}"><h2>Contents</h2><ol>' + "".join(
                f'<li class="l{lvl}"><span class="n">{html.escape(n)}</span><a href="#{sid}">{html.escape(t)}</a></li>'
                for lvl, t, sid, n in toc) + "</ol></nav>")
    p.append(f"<main>{content}</main></div></body></html>")
    return "".join(p)


# ============================================================================================ slides
SLIDE_CSS = """
:root{--accent:%(accent)s;--ink:#1d2430;--mut:#5d6878;--line:#dfe3ea;--soft:#f4f6f9}
*{box-sizing:border-box}
@page{size:1280px 720px;margin:0}
html{font-family:%(font)s;color:var(--ink);-webkit-print-color-adjust:exact;print-color-adjust:exact}
body{margin:0;background:#d9dde4}
.slide{width:1280px;height:720px;position:relative;overflow:hidden;background:#fff;padding:64px 88px 70px;
break-after:page;page-break-after:always;margin:0 auto}
@media screen{.slide{margin:24px auto;box-shadow:0 2px 10px rgba(0,0,0,.15)}}
.slide h1{font-size:34px;line-height:1.2;font-weight:650;margin:0 0 30px;max-width:1040px;letter-spacing:-.005em}
.slide .kicker{font-size:14px;letter-spacing:.14em;text-transform:uppercase;color:var(--accent);font-weight:600;margin-bottom:14px}
.slide .body{font-size:22px;line-height:1.45}
.slide .body p{margin:0 0 14px}.slide .body ul,.slide .body ol{margin:0 0 14px;padding-left:28px}
.slide .body li{margin:0 0 10px}.slide .body li li{font-size:19px;color:var(--mut);margin:6px 0}
.slide .body ul{list-style:none;padding-left:0}.slide .body ul>li{padding-left:26px;position:relative}
.slide .body ul>li::before{content:"";position:absolute;left:2px;top:.62em;width:9px;height:2px;background:var(--accent)}
.slide .body ol{padding-left:34px}.slide .body ol>li::marker{color:var(--accent);font-weight:600}
.slide table{border-collapse:collapse;width:100%%;font-size:17px}
.slide th{text-align:left;font-size:13px;text-transform:uppercase;letter-spacing:.06em;color:var(--mut);font-weight:600;border-bottom:2px solid var(--ink);padding:8px 10px}
.slide td{border-bottom:1px solid var(--line);padding:9px 10px;vertical-align:top}
.slide code{font-family:Consolas,Menlo,monospace;font-size:.85em;background:var(--soft);padding:1px 5px;border-radius:3px}
.slide pre{font-size:15px;background:var(--soft);padding:14px 18px;border-radius:4px;white-space:pre-wrap}
.slide figure{margin:0}.slide figure img{max-width:100%%;max-height:470px;border:1px solid var(--line);display:block}
.slide figcaption{font-size:14px;color:var(--mut);margin-top:8px}
.slide .callout{border-left:4px solid var(--accent);background:var(--soft);padding:14px 18px;margin:10px 0}
.slide .callout>b{display:block;font-size:12px;letter-spacing:.1em;text-transform:uppercase;color:var(--accent)}
.slide .src,.slide .derived{display:none}
.slide footer{position:absolute;left:88px;right:88px;bottom:28px;display:flex;justify-content:space-between;font-size:12px;color:#8a93a3}
.slide .logo{position:absolute;right:88px;top:40px;max-height:34px;max-width:160px}
.slide .rule{position:absolute;left:88px;top:40px;width:44px;height:4px;background:var(--accent)}
.layout-title{padding:0 88px;display:flex;flex-direction:column;justify-content:center;border-left:28px solid var(--accent)}
.layout-title h1{font-size:52px;max-width:960px;margin-bottom:22px}
.layout-title .body{font-size:24px;color:var(--mut)}
.layout-section{background:var(--ink);color:#fff;display:flex;flex-direction:column;justify-content:center}
.layout-section h1{font-size:46px;color:#fff}.layout-section .body{color:#c9d0db}
.layout-section footer{color:#8a93a3}.layout-section .num{font-size:20px;color:var(--accent);filter:brightness(1.6);font-weight:600;margin-bottom:16px}
.layout-statement{display:flex;flex-direction:column;justify-content:center}
.layout-statement h1{font-size:44px;line-height:1.25;max-width:1000px}
.layout-statement .body{font-size:24px;color:var(--mut);max-width:900px}
.cols{display:grid;grid-template-columns:1fr 1fr;gap:56px}
.imgsplit{display:grid;grid-template-columns:1.55fr 1fr;gap:44px;align-items:start}
.imgsplit .body{font-size:20px}
"""

LAYOUTS = {"title", "section", "bullets", "two-column", "image", "statement", "agenda", "closing"}


def parse_slides(md: str) -> tuple:
    meta, body = front_matter(md)
    raw = re.split(r"(?m)^\s*---\s*$", body)
    slides = []
    for chunk in raw:
        if not chunk.strip():
            continue
        lay = re.search(r"<!--\s*layout:\s*([\w-]+)\s*-->", chunk)
        layout = lay.group(1).lower() if lay else None
        chunk = re.sub(r"<!--\s*layout:.*?-->", "", chunk)
        notes = ""
        m = re.search(r"(?mi)^\s*(notes|speaker notes)\s*:\s*", chunk)
        if m:
            notes, chunk = chunk[m.end():].strip(), chunk[:m.start()]
        t = re.search(r"(?m)^#\s+(.+)$", chunk)
        title = t.group(1).strip() if t else ""
        rest = (chunk[:t.start()] + chunk[t.end():]) if t else chunk
        kick = re.search(r"(?m)^##\s+(.+)$", rest)
        kicker = ""
        if kick and not rest[:kick.start()].strip():
            kicker, rest = kick.group(1).strip(), rest[kick.end():]
        if not layout:
            layout = "title" if not slides else ("image" if re.search(r"(?m)^\s*!\[", rest) else "bullets")
        if layout not in LAYOUTS:
            layout = "bullets"
        srcs = sorted(set(TAG_RX.findall(chunk)))
        slides.append({"layout": layout, "title": title, "kicker": kicker, "body": rest.strip("\n"),
                       "notes": notes, "sources": srcs})
    return meta, slides


def render_slides_html(meta: dict, slides: list, s: dict, logo_rel) -> str:
    css = SLIDE_CSS % {"accent": s["accent"], "font": s["font"] or FONT_STACK}
    label = meta.get("confidential") or s["label"]
    out = [f'<!doctype html><html lang="{html.escape(meta.get("lang") or s["lang"])}"><head><meta charset="utf-8">'
           f'<title>{html.escape(meta.get("title") or (slides[0]["title"] if slides else "Slides"))}</title>'
           f"<style>{css}</style></head><body>"]
    sec = 0
    for n, sl in enumerate(slides, 1):
        lay = sl["layout"]
        used: set = set()
        body = sl["body"]
        if lay == "two-column" and re.search(r"(?m)^\s*\|\|\|\s*$", body):
            left, right = re.split(r"(?m)^\s*\|\|\|\s*$", body, maxsplit=1)
            inner = f'<div class="cols"><div>{md_blocks(left, "hide", [], used)}</div><div>{md_blocks(right, "hide", [], used)}</div></div>'
        elif lay == "image":
            im = re.search(r"(?m)^\s*!\[[^\]]*\]\([^)]+\)\s*$", body)
            if im:
                pic = md_blocks(im.group(0).strip(), "hide", [], used)
                txt = md_blocks(body[:im.start()] + body[im.end():], "hide", [], used)
                inner = f'<div class="imgsplit"><div>{pic}</div><div class="body">{txt}</div></div>'
            else:
                inner = md_blocks(body, "hide", [], used)
        else:
            inner = md_blocks(body, "hide", [], used)
        cls = {"agenda": "bullets", "closing": "statement"}.get(lay, lay)
        h = [f'<section class="slide layout-{cls}">']
        if cls not in ("title", "section"):
            h.append('<div class="rule"></div>')
        if logo_rel and cls in ("title", "bullets", "image", "two-column"):
            h.append(f'<img class="logo" src="{html.escape(logo_rel)}" alt="">')
        if cls == "section":
            sec += 1
            h.append(f'<div class="num">{sec:02d}</div>')
        if sl["kicker"]:
            h.append(f'<div class="kicker">{inline(sl["kicker"], "hide")}</div>')
        if sl["title"]:
            h.append(f"<h1>{inline(sl['title'], 'hide')}</h1>")
        h.append(f'<div class="body">{inner}</div>' if not inner.startswith('<div class="imgsplit"') else inner)
        if cls != "title":
            h.append(f"<footer><span>{html.escape(label)}</span><span>{n}</span></footer>")
        h.append("</section>")
        out.append("".join(h))
    out.append("</body></html>")
    return "\n".join(out)


# ============================================================================================ pdf
def find_browser(pref: str):
    if pref:
        if Path(pref).is_file():
            return pref
        w = shutil.which(pref)
        if w:
            return w
        raise SystemExit(f"browser not found: {pref}")
    for n in ("msedge", "microsoft-edge", "microsoft-edge-stable", "google-chrome", "google-chrome-stable", "chrome",
              "chromium", "chromium-browser"):
        w = shutil.which(n)
        if w:
            return w
    cands = []
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            cands += [Path(base) / "Microsoft/Edge/Application/msedge.exe", Path(base) / "Google/Chrome/Application/chrome.exe"]
    cands += [Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
              Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")]
    for c in cands:
        if c.is_file():
            return str(c)
    return None


def print_pdf(html_path: Path, pdf_path: Path, browser: str) -> bool:
    with tempfile.TemporaryDirectory() as prof:
        cmd = [browser, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
               f"--user-data-dir={prof}", "--no-pdf-header-footer", "--print-to-pdf-no-header",
               "--run-all-compositor-stages-before-draw", "--virtual-time-budget=4000",
               f"--print-to-pdf={pdf_path}", html_path.resolve().as_uri()]
        if os.environ.get("SAC_PUBLISH_NO_SANDBOX"):
            cmd.insert(1, "--no-sandbox")
        try:
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180, check=False)
        except (OSError, subprocess.TimeoutExpired) as ex:
            print(f"  PDF failed: {type(ex).__name__}")
            return False
    return pdf_path.is_file() and pdf_path.stat().st_size > 1000


# ============================================================================================ pptx
def build_pptx(meta: dict, slides: list, s: dict, md_dir: Path, out: Path) -> bool:
    try:
        from pptx import Presentation
        from pptx.dml.color import RGBColor
        from pptx.enum.text import MSO_ANCHOR
        from pptx.oxml.ns import qn
        from pptx.util import Emu, Inches, Pt
    except ImportError:
        print("  PPTX skipped: python-pptx is not installed (pip install python-pptx)")
        return False
    acc = RGBColor.from_string(s["accent"][1:])
    _a = [int(s["accent"][k:k + 2], 16) for k in (1, 3, 5)]
    acc_light = RGBColor(*[int(c + (255 - c) * 0.45) for c in _a])
    ink, mut, line = RGBColor(0x1D, 0x24, 0x30), RGBColor(0x5D, 0x68, 0x78), RGBColor(0xDF, 0xE3, 0xEA)
    font = (s["font"].split(",")[0].strip('" ') if s["font"] else "Segoe UI")
    label = meta.get("confidential") or s["label"]
    tpl = s["pptx_template"]
    prs = Presentation(tpl) if tpl else Presentation()
    if tpl:  # drop example slides of the template, keep masters and layouts
        lst = prs.slides._sldIdLst
        for sid in list(lst):
            prs.part.drop_rel(sid.get(qn("r:id")))
            lst.remove(sid)
    else:
        prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    W, H = prs.slide_width, prs.slide_height
    M = Inches(0.9)

    def layout_by(names, idx):
        for ly in prs.slide_layouts:
            if ly.name.lower() in names:
                return ly
        return prs.slide_layouts[min(idx, len(prs.slide_layouts) - 1)]

    def clean(t):
        t = TAG_RX.sub("", t).replace("(derived)", "")
        return re.sub(r"\s{2,}", " ", t).strip()

    def runs(par, text, size=None, color=None, bold=None):
        parts = re.split(r"(\*\*.+?\*\*|`[^`]+`)", clean(text))
        for part in parts:
            if not part:
                continue
            r = par.add_run()
            if part.startswith("**") and part.endswith("**"):
                r.text, r.font.bold = part[2:-2], True
            elif part.startswith("`") and part.endswith("`"):
                r.text, r.font.name = part[1:-1], "Consolas"
            else:
                r.text = re.sub(r"(?<!\w)[*_](.+?)[*_](?!\w)", r"\1", part)
            if size:
                r.font.size = Pt(size)
            if color is not None:
                r.font.color.rgb = color
            if bold is not None and not (part.startswith("**")):
                r.font.bold = bold
            if not tpl and not part.startswith("`"):
                r.font.name = font

    def bullet(par, char="–", level=0):
        pPr = par._p.get_or_add_pPr()
        for tag in ("a:buNone", "a:buChar", "a:buAutoNum"):
            for el in pPr.findall(qn(tag)):
                pPr.remove(el)
        indent = 342900 + level * 342900
        pPr.set("marL", str(indent))
        pPr.set("indent", str(-228600))
        bu = pPr.makeelement(qn("a:buChar"), {"char": char})
        pPr.append(bu)

    def numbered(par, level=0):
        pPr = par._p.get_or_add_pPr()
        pPr.set("marL", str(457200 + level * 342900))
        pPr.set("indent", str(-342900))
        pPr.append(pPr.makeelement(qn("a:buAutoNum"), {"type": "arabicPeriod"}))

    def fill_text(tf, md_text, size=20):
        tf.word_wrap = True
        first = True
        for ln in md_text.splitlines():
            if not ln.strip() or re.match(r"^\s*!\[", ln) or ln.strip().startswith("|"):
                continue
            m = re.match(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$", ln)
            par = tf.paragraphs[0] if first else tf.add_paragraph()
            first = False
            if m:
                lvl = min(len(m.group(1)) // 2, 2)
                runs(par, m.group(3), size=size - 3 * lvl, color=ink if lvl == 0 else mut)
                if not tpl:
                    (numbered(par, lvl) if m.group(2)[0].isdigit() else bullet(par, "–", lvl))
                else:
                    par.level = lvl
            else:
                txt = re.sub(r"^#+\s*", "", ln.strip())
                runs(par, txt, size=size, color=ink, bold=ln.strip().startswith("#") or None)
            par.space_after = Pt(8)

    def add_table(slide, md_text, top, left, width):
        rows = [ln for ln in md_text.splitlines() if ln.strip().startswith("|")]
        rows = [r for k, r in enumerate(rows) if not re.match(r"^\|?\s*:?-{2,}", r.strip())]
        if not rows:
            return top
        cells = [[clean(c) for c in r.strip().strip("|").split("|")] for r in rows]
        ncol = max(len(r) for r in cells)
        rh = Inches(0.42)
        shape = slide.shapes.add_table(len(cells), ncol, left, top, width, rh * len(cells))
        tbl = shape.table
        tblPr = tbl._tbl.tblPr
        for el in list(tblPr):
            if el.tag == qn("a:tableStyleId"):
                tblPr.remove(el)
        st = tblPr.makeelement(qn("a:tableStyleId"), {})
        st.text = "{2D5ABB26-0587-4C30-8999-92F81FD0307C}"  # "No Style, No Grid"
        tblPr.append(st)
        for r, row in enumerate(cells):
            for c in range(ncol):
                cell = tbl.cell(r, c)
                cell.text = ""
                p = cell.text_frame.paragraphs[0]
                runs(p, row[c] if c < len(row) else "", size=12 if r == 0 else 14,
                     color=mut if r == 0 else ink, bold=(r == 0) or None)
                cell.margin_left = cell.margin_right = Inches(0.08)
                cell.fill.background()
                tcPr = cell._tc.get_or_add_tcPr()
                ln = tcPr.makeelement(qn("a:lnB"), {"w": "19050" if r == 0 else "6350"})
                sf = ln.makeelement(qn("a:solidFill"), {})
                clr = sf.makeelement(qn("a:srgbClr"), {"val": "1D2430" if r == 0 else "DFE3EA"})
                sf.append(clr)
                ln.append(sf)
                tcPr.append(ln)
        return top + rh * len(cells)

    def add_picture(slide, md_text, left, top, maxw, maxh):
        im = re.search(r"!\[[^\]]*\]\(([^)\s]+)\)", md_text)
        if not im:
            return False
        p = (md_dir / im.group(1)).resolve()
        if not p.is_file():
            box = slide.shapes.add_textbox(left, top, maxw, Inches(0.5))
            box.text_frame.text = f"[missing image: {im.group(1)}]"
            return True
        pic = slide.shapes.add_picture(str(p), left, top)
        ratio = min(maxw / pic.width, maxh / pic.height, 1.0)
        pic.width, pic.height = int(pic.width * ratio), int(pic.height * ratio)
        pic.line.color.rgb = line
        pic.line.width = Pt(0.75)
        return True

    def deco(slide, n, dark=False):
        if tpl:
            return
        if not dark:
            bar = slide.shapes.add_shape(1, M, Inches(0.55), Inches(0.6), Emu(45720))
            bar.fill.solid()
            bar.fill.fore_color.rgb = acc
            bar.line.fill.background()
        ft = slide.shapes.add_textbox(M, H - Inches(0.6), W - 2 * M, Inches(0.3)).text_frame
        p = ft.paragraphs[0]
        runs(p, label or " ", size=10, color=RGBColor(0x8A, 0x93, 0xA3))
        nb = slide.shapes.add_textbox(W - M - Inches(1), H - Inches(0.6), Inches(1), Inches(0.3)).text_frame
        pn = nb.paragraphs[0]
        pn.alignment = 3  # right
        runs(pn, str(n), size=10, color=RGBColor(0x8A, 0x93, 0xA3))

    blank = layout_by({"blank", "leer"}, 6)
    sec = 0
    for n, sl in enumerate(slides, 1):
        lay = {"agenda": "bullets", "closing": "statement"}.get(sl["layout"], sl["layout"])
        body = sl["body"]
        if tpl:
            ly = {"title": layout_by({"title slide", "titelfolie"}, 0),
                  "section": layout_by({"section header", "abschnittsüberschrift"}, 2),
                  "two-column": layout_by({"two content", "zwei inhalte"}, 3)}.get(
                lay, layout_by({"title and content", "titel und inhalt"}, 1))
            slide = prs.slides.add_slide(ly)
            phs = list(slide.placeholders)
            if slide.shapes.title is not None:
                slide.shapes.title.text = clean(sl["title"])
            bodies = [ph for ph in phs if ph.placeholder_format.idx != 0]
            if lay == "two-column" and len(bodies) >= 2 and re.search(r"(?m)^\s*\|\|\|\s*$", body):
                left, right = re.split(r"(?m)^\s*\|\|\|\s*$", body, maxsplit=1)
                fill_text(bodies[0].text_frame, left)
                fill_text(bodies[1].text_frame, right)
            elif bodies:
                txt = "\n".join(x for x in [sl["kicker"], body] if x)
                fill_text(bodies[0].text_frame, re.sub(r"(?m)^\s*\|\|\|\s*$", "", txt), size=18)
                if "|" in body:
                    add_table(slide, body, Inches(2.0), Inches(0.8), W - Inches(1.6))
                if "![" in body:
                    add_picture(slide, body, W // 2, Inches(1.8), W // 2 - Inches(0.6), H - Inches(2.6))
        else:
            slide = prs.slides.add_slide(blank)
            if lay == "title":
                band = slide.shapes.add_shape(1, 0, 0, Inches(0.38), H)
                band.fill.solid()
                band.fill.fore_color.rgb = acc
                band.line.fill.background()
                if sl["kicker"]:
                    kb = slide.shapes.add_textbox(Inches(1.2), Inches(1.9), W - Inches(2.4), Inches(0.4)).text_frame
                    runs(kb.paragraphs[0], sl["kicker"].upper(), size=13, color=acc, bold=True)
                tb = slide.shapes.add_textbox(Inches(1.2), Inches(2.3), W - Inches(2.4), Inches(1.8)).text_frame
                tb.word_wrap = True
                tb.vertical_anchor = MSO_ANCHOR.BOTTOM
                runs(tb.paragraphs[0], sl["title"], size=40, color=ink, bold=True)
                st = slide.shapes.add_textbox(Inches(1.2), Inches(4.25), W - Inches(2.4), Inches(1.6)).text_frame
                st.word_wrap = True
                fill_text(st, body, size=20)
                for par in st.paragraphs:
                    for r in par.runs:
                        r.font.color.rgb = mut
                if s["logo"] and Path(s["logo"]).is_file():
                    slide.shapes.add_picture(s["logo"], W - Inches(2.6), Inches(0.6), height=Inches(0.5))
            elif lay == "section":
                sec += 1
                bg = slide.background.fill
                bg.solid()
                bg.fore_color.rgb = ink
                nb = slide.shapes.add_textbox(M, Inches(2.4), Inches(3), Inches(0.5)).text_frame
                runs(nb.paragraphs[0], f"{sec:02d}", size=20, color=acc_light, bold=True)
                tb = slide.shapes.add_textbox(M, Inches(2.95), W - 2 * M, Inches(1.4)).text_frame
                tb.word_wrap = True
                runs(tb.paragraphs[0], sl["title"], size=36, color=RGBColor(0xFF, 0xFF, 0xFF), bold=True)
                if body.strip():
                    sb = slide.shapes.add_textbox(M, Inches(4.4), W - 2 * M, Inches(1.2)).text_frame
                    sb.word_wrap = True
                    fill_text(sb, body, size=18)
                    for par in sb.paragraphs:
                        for r in par.runs:
                            r.font.color.rgb = RGBColor(0xC9, 0xD0, 0xDB)
                deco(slide, n, dark=True)
            else:
                top = Inches(0.85)
                if sl["kicker"]:
                    kb = slide.shapes.add_textbox(M, top, W - 2 * M, Inches(0.4)).text_frame
                    runs(kb.paragraphs[0], sl["kicker"].upper(), size=12, color=acc, bold=True)
                    top += Inches(0.4)
                big = lay == "statement"
                tb = slide.shapes.add_textbox(M, top if not big else Inches(2.4), W - 2 * M,
                                              Inches(1.2) if not big else Inches(2)).text_frame
                tb.word_wrap = True
                runs(tb.paragraphs[0], sl["title"], size=28 if not big else 36, color=ink, bold=True)
                btop = top + Inches(1.35) if not big else Inches(4.5)
                bh = H - btop - Inches(0.9)
                if lay == "two-column" and re.search(r"(?m)^\s*\|\|\|\s*$", body):
                    left, right = re.split(r"(?m)^\s*\|\|\|\s*$", body, maxsplit=1)
                    cw = (W - 2 * M - Inches(0.6)) // 2
                    for k, part in enumerate((left, right)):
                        x = M + k * (cw + Inches(0.6))
                        if "|" in part and re.search(r"(?m)^\s*\|", part):
                            add_table(slide, part, btop, x, cw)
                        elif re.search(r"!\[", part):
                            add_picture(slide, part, x, btop, cw, bh)
                        else:
                            fill_text(slide.shapes.add_textbox(x, btop, cw, bh).text_frame, part, size=18)
                elif lay == "image" and re.search(r"!\[", body):
                    pw = int((W - 2 * M) * 0.6)
                    add_picture(slide, body, M, btop, pw, bh)
                    fill_text(slide.shapes.add_textbox(M + pw + Inches(0.4), btop, W - 2 * M - pw - Inches(0.4), bh)
                              .text_frame, body, size=17)
                else:
                    y = btop
                    if re.search(r"(?m)^\s*\|", body):
                        pre = body.split("|", 1)[0]
                        if pre.strip():
                            box = slide.shapes.add_textbox(M, y, W - 2 * M, Inches(0.8))
                            fill_text(box.text_frame, pre, size=18)
                            y += Inches(0.8)
                        add_table(slide, body, y, M, W - 2 * M)
                    else:
                        bt = slide.shapes.add_textbox(M, y, W - 2 * M, bh).text_frame
                        fill_text(bt, body, size=22 if not big else 20)
                        if big:
                            for par in bt.paragraphs:
                                for r in par.runs:
                                    r.font.color.rgb = mut
                deco(slide, n)
        notes = sl["notes"]
        if sl["sources"]:
            notes = (notes + "\n\n" if notes else "") + "Sources: " + ", ".join(f"[{x}]" for x in sl["sources"])
        if notes:
            slide.notes_slide.notes_text_frame.text = notes
    cp = prs.core_properties
    cp.title = meta.get("title") or (slides[0]["title"] if slides else "")
    cp.author = cp.last_modified_by = meta.get("author", "")
    cp.comments = cp.keywords = cp.subject = ""
    cp.revision = 1
    import datetime as _dt
    cp.created = cp.modified = _dt.datetime.now().replace(microsecond=0)
    prs.save(out)
    return True


# ============================================================================================ check
def check(paths: list) -> int:
    files = []
    for p in paths:
        p = Path(p)
        files += sorted(p.rglob("*.md")) if p.is_dir() else [p]
    issues = 0
    for f in files:
        txt = f.read_text(encoding="utf-8", errors="replace")
        rel = f.as_posix()
        for k, ln in enumerate(txt.splitlines(), 1):
            for rx in FILLER:
                if re.search(rx, ln, re.I):
                    print(f"{rel}:{k}: filler phrase /{rx}/: {ln.strip()[:100]}")
                    issues += 1
            if EMOJI_RX.search(ln):
                print(f"{rel}:{k}: emoji: {ln.strip()[:100]}")
                issues += 1
            if ln.count("!") >= 2 and not ln.strip().startswith(("|", "!", "`")):
                print(f"{rel}:{k}: exclamation marks: {ln.strip()[:100]}")
                issues += 1
        if "slide" in f.name.lower() or "deck" in f.name.lower():
            _, slides = parse_slides(txt)
            for n, sl in enumerate(slides, 1):
                words = len(re.findall(r"\w+", TAG_RX.sub("", sl["body"])))
                bullets = len(re.findall(r"(?m)^\s*[-*+]\s", sl["body"]))
                if words > 70:
                    print(f"{rel}: slide {n} '{sl['title'][:40]}': {words} words (keep under ~60)")
                    issues += 1
                if bullets > 6:
                    print(f"{rel}: slide {n} '{sl['title'][:40]}': {bullets} bullets (keep under 6)")
                    issues += 1
                if sl["layout"] not in ("title", "section") and len(sl["title"].split()) < 3:
                    print(f"{rel}: slide {n}: title '{sl['title']}' is a label, not a message (write an action title)")
                    issues += 1
        for im in re.findall(r"!\[[^\]]*\]\(([^)\s]+)\)", txt):
            if not (f.parent / im).is_file():
                print(f"{rel}: missing image {im}")
                issues += 1
    print(f"{len(files)} files checked, {issues} findings")
    return 1 if issues else 0


# ============================================================================================ main
def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["doc", "slides", "check"])
    ap.add_argument("paths", nargs="+", help="Markdown file(s); for check also folders")
    ap.add_argument("--config", help="INI with a [publish] section (default: sac_app_inventory.ini next to the script)")
    ap.add_argument("--out-dir", help="where to write the results (default: next to the Markdown file)")
    ap.add_argument("--layout", choices=["standard", "compact"], default="standard",
                    help="doc only: compact = two-column one-pager without cover (cheat sheets)")
    ap.add_argument("--accent", help="accent colour, e.g. #1f5f8b (your corporate colour)")
    ap.add_argument("--font", help="CSS font stack / PowerPoint font name, e.g. 'Arial'")
    ap.add_argument("--logo", help="logo image for cover and title slide")
    ap.add_argument("--label", help="footer label, e.g. 'Internal' or 'Confidential - for training only'")
    ap.add_argument("--tags", choices=["subtle", "show", "hide"], help="source tags [F]/[I]/...: subtle (default), "
                    "show, hide (customer copy). Slides always move them into the speaker notes")
    ap.add_argument("--paper", help="doc paper size: A4 (default) or Letter")
    ap.add_argument("--lang", help="document language code (hyphenation, default en)")
    ap.add_argument("--pptx-template", dest="pptx_template", help="corporate .pptx whose masters and layouts are used")
    ap.add_argument("--browser", help="path to msedge/chrome/chromium for PDF printing")
    ap.add_argument("--no-pdf", action="store_true", help="write HTML only")
    ap.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    a = ap.parse_args()
    if a.command == "check":
        sys.exit(check(a.paths))
    s = settings(a)
    browser = None if a.no_pdf else find_browser(s["browser"])
    if not a.no_pdf and not browser:
        print("no Edge/Chrome/Chromium found: writing HTML only (set SAC_PUBLISH_BROWSER or --browser for PDF)")
    for src in a.paths:
        src = Path(src)
        md = src.read_text(encoding="utf-8")
        out_dir = Path(a.out_dir) if a.out_dir else src.parent
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = src.stem
        logo_rel = None
        if s["logo"]:
            lp = Path(s["logo"]).resolve()
            if not lp.is_file():
                raise SystemExit(f"logo not found: {lp}")
            logo_rel = lp.as_uri()
        # HTML is written next to the Markdown so relative image paths resolve
        html_path = src.parent / f"{stem}.html"
        if a.command == "doc":
            html_path.write_text(render_doc(md, s, a.layout, logo_rel), encoding="utf-8")
            made = [html_path.name]
        else:
            meta, slides = parse_slides(md)
            if not slides:
                raise SystemExit(f"{src}: no slides found (separate slides with a line '---')")
            html_path.write_text(render_slides_html(meta, slides, s, logo_rel), encoding="utf-8")
            made = [html_path.name]
            pptx = out_dir / f"{stem}.pptx"
            if build_pptx(meta, slides, s, src.parent, pptx):
                made.append(pptx.name)
        if browser:
            pdf = out_dir / f"{stem}.pdf"
            if print_pdf(html_path, pdf, browser):
                made.append(pdf.name)
            else:
                print(f"  PDF not created for {src.name} (browser: {browser})")
        if out_dir.resolve() != src.parent.resolve():
            shutil.move(str(html_path), str(out_dir / html_path.name))
        print(f"{src} -> {', '.join(made)}")


if __name__ == "__main__":
    main()
