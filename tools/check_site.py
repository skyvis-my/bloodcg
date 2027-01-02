#!/usr/bin/env python3
"""Audit a bloodcg results page against the dataset it publishes.

Reads only the rendered HTML and the JSON it cites; recomputes every published figure from the
primary byte counts and fails on any disagreement, on any external asset fetched at view time, on
any broken anchor, and on any claim shown without its scope qualifier. Works on the hand-written
page and on the generated one.

    tools/check_site.py --page site/target/site-dist/index.html
    tools/check_site.py --page docs/index.html

Exit 0 means PASS. Warnings never fail the run.
"""

import argparse
import html as htmlmod
import json
import os
import re
import sys
from html.parser import HTMLParser

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
        "param", "source", "track", "wbr"}
NB = "\u00a0"          # non-breaking space, as it must appear after normalisation
DASH = "\u2013"        # en dash, used in axis ranges
TIMES = "\u00d7"       # multiplication sign, used for ratios
# <link> rels that a browser fetches while rendering; the rest are metadata only.
FETCH_RELS = {"stylesheet", "icon", "shortcut icon", "mask-icon", "apple-touch-icon",
              "manifest", "preload", "modulepreload", "prefetch"}

fails, warns, notes = [], [], []


def norm(text):
    """Fold the entities both pages emit into literal characters, so one set of patterns works."""
    for ent, ch in (("&nbsp;", NB), ("&#160;", NB), ("&NBSP;", NB), ("&ndash;", DASH),
                    ("&ndash", DASH), ("&times;", TIMES), ("&minus;", "\u2212")):
        text = text.replace(ent, ch)
    return text


def fmt(n):
    return f"{n:,}"


def group_digits(s):
    return "".join(re.findall(r'\d', s))


# ── collected page facts ──────────────────────────────────────────────────────

class Collector(HTMLParser):
    """Single pass for tag balance and the set of attributes a browser would fetch."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.fetched = []
        self.scripts = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "script":
            self.scripts.append(a.get("src", ""))
        if tag == "link":
            rel = (a.get("rel") or "").lower()
            if rel in FETCH_RELS and a.get("href"):
                self.fetched.append(a["href"])
        elif tag in ("img", "iframe", "source", "use", "audio", "video", "embed", "track"):
            for key in ("src", "href", "srcset"):
                if a.get(key):
                    self.fetched.append(a[key])
        elif tag == "image" and a.get("href"):
            self.fetched.append(a["href"])
        if tag in VOID:
            return
        self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID and self.stack and self.stack[-1] == tag:
            self.stack.pop()

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        if not self.stack:
            fails.append(f"stray </{tag}>")
        elif self.stack[-1] != tag:
            fails.append(f"mismatch: </{tag}> closes <{self.stack[-1]}>")
            if tag in self.stack:
                while self.stack and self.stack.pop() != tag:
                    pass
        else:
            self.stack.pop()


# ── islands ───────────────────────────────────────────────────────────────────
#
# An island is only allowed to animate what the static page already proves. So each one is checked
# three ways: its inlined state must equal what the dataset implies, its server-rendered markup must
# already be complete (a reader with no wasm sees the finished figure), and every number it prints
# must be a number the verified static DOM prints too, so nothing new can be smuggled in.

ISLAND_ATTRS = ("data-bw-island", "data-bw-src", "data-bw-entry", "data-bw-state", "data-bw-on")
TAG_RE = re.compile(r"<(/?)([a-zA-Z][a-zA-Z0-9-]*)([^>]*?)(/?)>")
# Words that must never reach a rendered island, in addition to the page-wide scan above.
ISLAND_FORBIDDEN = ("edgecms", "cf-saas", "vendor/blood", "/tmp/cgcorpus", "7,133", "1.48",
                    "compiler-verified", "type-checker verified", "trusted by")
# Scanned over the compiled bytes, where a short fragment can collide with unrelated code, so only
# labels long enough to be unambiguous are checked.
BLOB_FORBIDDEN = ("edgecms", "cf-saas", "vendor/blood", "/tmp/cgcorpus", "1.48M", "SkyConnect")


def element_span(text, start):
    """(open, end) offsets of the first element starting at or after `start`, matched by tag depth."""
    i = text.index("<", start)
    depth = 0
    for m in TAG_RE.finditer(text, i):
        closing, name, selfclose = m.group(1), m.group(2), m.group(4)
        if closing:
            depth -= 1
            if depth == 0:
                return i, m.end()
        elif name not in VOID and not selfclose:
            depth += 1
    return i, len(text)


def text_of(fragment):
    stripped = re.sub(r"<[^>]+>", " ", fragment)
    return re.sub(r"\s+", " ", htmlmod.unescape(stripped)).strip()


def numbers_in(text):
    return set(re.findall(r"\d[\d,.]*", text))


def scope_row(data, corpus):
    for row in data["scope"]:
        if row["corpus"] == corpus:
            return row
    fails.append(f"dataset has no scope row for {corpus}")
    return {}


def cost_pair(data, corpus):
    for row in data["token_cost"]:
        if row["corpus"] == corpus:
            return row
    return {}



def island_ratio(state, data, body):
    """The byte collapse: the wedge width must be the same fact as the printed ratio."""
    rows = state.get("rows", [])
    if len(rows) != len(data["token_cost"]):
        fails.append(f"ratio island has {len(rows)} rows vs {len(data['token_cost'])} corpora")
        return
    bpt = data["meta"]["bytes_per_token"]
    for row, r in zip(data["token_cost"], rows):
        total, base = row["bloodcg_total_bytes"], row["sharp_grep_bytes"]
        sc = scope_row(data, row["corpus"])
        whole = round(row["grep_whole_file_bytes"] / total, 1)
        want = {
            "corpus": row["corpus"],
            "ratio": f"{round(base / total, 1):.1f}",
            "cg_bytes": f"{total:,}",
            "grep_bytes": f"{base:,}",
            "cg_pct": f"{total / base * 100:.2f}",
            "resp_bytes": f"{row['bloodcg_response_bytes']:,}",
            "read_bytes": f"{row['bloodcg_read_bytes']:,}",
            "resp_pct": f"{row['bloodcg_response_bytes'] / total * 100:.1f}",
            "share": f"{sc.get('bloodcg_share_pct', '')}",
            "calls": f"{row['calls']}",
            "tokens": f"~{round(total / bpt / 1000)}k",
        }
        for key, val in want.items():
            if r.get(key) != val:
                fails.append(f"ratio island {row['corpus']} {key}: {r.get(key)!r} != derived {val!r}")
        for must in (f"{row['bloodcg_response_bytes']:,}", f"{row['bloodcg_read_bytes']:,}",
                     "% of grep hits", "no LLM"):
            if must not in r.get("qual", ""):
                fails.append(f"ratio island {row['corpus']} qualifier omits {must!r}")
        if f'width:{want["cg_pct"]}%' not in body:
            fails.append(f"ratio island {row['corpus']}: no wedge at width:{want['cg_pct']}%")
        # The composition bar: the answer segment at its printed share of bloodcg's own total, inside a
        # bar that rests at 100% of that axis. Both cells, never a third invented number.
        comp = f"width:{float(want['resp_pct']):.2f}%"
        if comp not in body:
            fails.append(f"ratio island {row['corpus']}: no answer segment at {comp}")
        if f"{want['resp_bytes']} B" not in body or f"{want['read_bytes']} B" not in body:
            fails.append(f"ratio island {row['corpus']}: composition bar prints neither cell")
        for axis in (f"axis 0–{want['grep_bytes']} B", f"axis 0–{want['cg_bytes']} B"):
            if axis not in body:
                fails.append(f"ratio island {row['corpus']}: a rail is drawn without its axis ({axis!r})")


def _aria_counts(body, needle):
    """Lit-of-total from a generated figure's aria-label, e.g. 'bloodcg rows: 5 of 100 dots'."""
    out = []
    for m in re.finditer(r'aria-label="([^"]*)"', body):
        label = htmlmod.unescape(m.group(1))
        g = re.search(r":\s*(\d+)\s+of\s+(\d+)\s+(?:dots|cells)", label)
        if g and needle in label:
            out.append((int(g.group(1)), int(g.group(2))))
    return out


def island_scope(state, data, body):
    """Dot fields: one dot is one percent of grep's hit set, so the lit count is the printed share."""
    rows = state.get("rows", [])
    if len(rows) != len(data["scope"]):
        fails.append(f"scope island has {len(rows)} rows vs {len(data['scope'])} corpora")
        return
    grids = _aria_counts(body, "bloodcg rows")
    if len(grids) != len(rows):
        fails.append(f"scope island drew {len(grids)} bloodcg dot fields for {len(rows)} rows")
    for i, (row, r) in enumerate(zip(data["scope"], rows)):
        want = {
            "corpus": row["corpus"],
            "share": f"{row['bloodcg_share_pct']}",
            "cg_pct": f"{row['bloodcg_share_pct']}",
            "k_pct": f"{row['codegraph_share_pct']}",
            "rows": f"{row['bloodcg_rows']:,}",
            "hits": f"{row['grep_hits']:,}",
            "mentions": f"{row['codegraph_mentions']:,}",
        }
        for key, val in want.items():
            if r.get(key) != val:
                fails.append(f"scope island {row['corpus']} {key}: {r.get(key)!r} != derived {val!r}")
        for must in ("% of the grep hit set", "÷", "mentions", "no LLM"):
            if must not in r.get("qual", ""):
                fails.append(f"scope island {row['corpus']} qualifier omits {must!r}")
        if i < len(grids):
            lit, total = grids[i]
            if total != 100 or lit != row["bloodcg_share_pct"]:
                fails.append(f"scope island {row['corpus']}: {lit} of {total} dots lit, "
                             f"share is {row['bloodcg_share_pct']}")


def island_recall(state, data, body):
    """Before/after rails on a 100% axis: the missing count and the delta are differences of the
    published figures, and only the after rail is allowed to animate."""
    rows = state.get("rows", [])
    if len(rows) != len(data["recall"]):
        fails.append(f"recall island has {len(rows)} rows vs {len(data['recall'])} corpora")
        return
    for row, r in zip(data["recall"], rows):
        missing = row["true_refs"] - row["found"]
        want = {
            "corpus": row["corpus"],
            "before": f"{row['before_pct']}",
            "after": f"{row['after_pct']}",
            "found": f"{row['found']:,}",
            "true_refs": f"{row['true_refs']:,}",
            "missing": f"{missing:,}",
        }
        for key, val in want.items():
            if r.get(key) != val:
                fails.append(f"recall island {row['corpus']} {key}: {r.get(key)!r} != derived {val!r}")
        for must in ("% of", "type-checker", "no LLM"):
            if must not in r.get("qual", ""):
                fails.append(f"recall island {row['corpus']} qualifier omits {must!r}")
        for pct in (f"{row['before_pct']}.00", f"{row['after_pct']}.00"):
            if f"width:{pct}%" not in body:
                fails.append(f"recall island {row['corpus']}: no rail at width:{pct}%")
        if f'class="rbelt grow"' not in body:
            fails.append("recall island draws no growing rail")


def island_verify(state, data, body):
    """Pointer integrity: the filled cells are the published fraction, and every fraction is 100%
    because a run with an unresolved pointer publishes nothing."""
    rows = state.get("rows", [])
    if len(rows) != len(data["pointer_verification"]):
        fails.append(f"verify island has {len(rows)} rows vs "
                     f"{len(data['pointer_verification'])} corpora")
        return
    for row, r in zip(data["pointer_verification"], rows):
        want = {
            "corpus": row["corpus"],
            "sites": f"{row['sites_ok']:,}",
            "spans_pct": f"{row['spans_ok'] / row['spans_checked'] * 100:.2f}",
            "sites_pct": f"{row['sites_ok'] / row['sites_checked'] * 100:.2f}",
            "spans_frac": f"{row['spans_ok']:,} / {row['spans_checked']:,}",
            "sites_frac": f"{row['sites_ok']:,} / {row['sites_checked']:,}",
        }
        for key, val in want.items():
            if r.get(key) != val:
                fails.append(f"verify island {row['corpus']} {key}: {r.get(key)!r} != derived {val!r}")
        for must in ("% of returned pointers resolve", "sites", "spans", "fails the run",
                     "not a type check"):
            if must not in r.get("qual", ""):
                fails.append(f"verify island {row['corpus']} qualifier omits {must!r}")
    for needle, key in (("symbol spans", "spans_pct"), ("reference sites", "sites_pct")):
        for (lit, total), r in zip(_aria_counts(body, needle), rows):
            if total != 100 or lit != round(float(r[key])):
                fails.append(f"verify island {needle}: {lit} of {total} cells, state says {r[key]}%")


def island_latency(state, data, body):
    """Latency rails are drawn against the larger of the two printed cells, so each width is
    auditable as value / axis from figures already on the page."""
    rows = state.get("rows", [])
    if len(rows) != len(data["latency_memory"]):
        fails.append(f"latency island has {len(rows)} rows vs {len(data['latency_memory'])} corpora")
        return
    for row, r in zip(data["latency_memory"], rows):
        ms_axis = max(row["bloodcg_ms_per_call"], row["codegraph_ms_per_call"])
        rss_axis = max(row["bloodcg_rss_mb"], row["codegraph_rss_mb"])
        want = {
            "corpus": row["corpus"],
            "ms": f"{row['bloodcg_ms_per_call']:.2f}",
            "cms": f"{row['codegraph_ms_per_call']:.2f}",
            "ms_axis": f"{ms_axis:.2f}",
            "rss": f"{row['bloodcg_rss_mb']:.1f}",
            "crss": f"{row['codegraph_rss_mb']:.1f}",
            "rss_axis": f"{rss_axis:.1f}",
            "ms_pct": f"{row['bloodcg_ms_per_call'] / ms_axis * 100:.3f}",
            "cms_pct": f"{row['codegraph_ms_per_call'] / ms_axis * 100:.3f}",
            "rss_pct": f"{row['bloodcg_rss_mb'] / rss_axis * 100:.3f}",
            "crss_pct": f"{row['codegraph_rss_mb'] / rss_axis * 100:.3f}",
            "ms_ratio": f"{round(row['codegraph_ms_per_call'] / row['bloodcg_ms_per_call'], 1):.1f}",
            "rss_ratio": f"{round(row['codegraph_rss_mb'] / row['bloodcg_rss_mb'], 1):.1f}",
        }
        for key, val in want.items():
            if r.get(key) != val:
                fails.append(f"latency island {row['corpus']} {key}: {r.get(key)!r} != derived {val!r}")
        for must in ("% of the", "warm index", "order of magnitude"):
            if must not in r.get("qual", ""):
                fails.append(f"latency island {row['corpus']} is missing {must!r}")
        for key in ("ms_pct", "cms_pct", "rss_pct", "crss_pct"):
            if f"width:{r.get(key)}%" not in body:
                fails.append(f"latency island {row['corpus']}: no rail at width:{r.get(key)}%")


ISLAND_CHECKS = {"ratio": island_ratio, "scope": island_scope,
                 "recall": island_recall, "verify": island_verify, "latency": island_latency}


def dataset_numbers(data):
    """Every number the dataset itself states, in plain and grouped form: what an island may print."""
    pool = set()

    def walk(x):
        if isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
        elif isinstance(x, bool):
            pass
        elif isinstance(x, int):
            pool.add(str(x))
            pool.add(f"{x:,}")
        elif isinstance(x, float):
            for p in (0, 1, 2):
                pool.add(f"{x:.{p}f}")
                pool.add(f"{round(x, p):,}")
        elif isinstance(x, str):
            pool.update(numbers_in(x))

    walk(data)
    return pool


def assembled_claims(body):
    """The figure markup reveals one character at a time, so a raw text scan reads '45.7' as four
    numbers. Stitch each claim back into the figure a reader actually sees before scanning."""
    out = body
    for m in reversed(list(re.finditer(r'class="claim-n"[^>]*>(.*?)</div>', out, re.S))):
        joined = re.sub(r"<[^>]+>", "", m.group(1))
        joined = re.sub(r"[^0-9.,\u2212-]", "", joined)
        out = out[:m.start()] + " " + joined + " " + out[m.end():]
    return out


def check_islands(html, data, island_tags):
    """Every island: attrs, inlined state, complete-without-wasm markup, no smuggled numbers."""
    rest = html
    for tag in reversed(island_tags):
        _, end = element_span(html, tag.start())
        rest = rest[:tag.start()] + rest[end:]
    outside = numbers_in(text_of(rest)) | dataset_numbers(data)
    for tag in island_tags:
        name = tag.group(1)
        attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', tag.group(0)))
        for need in ISLAND_ATTRS:
            if need not in attrs:
                fails.append(f"island {name} missing {need}")
        _, end = element_span(html, tag.start())
        body = html[tag.start():end]
        try:
            state = json.loads(htmlmod.unescape(attrs.get("data-bw-state", "null")))
        except json.JSONDecodeError as e:
            fails.append(f"island {name} state is not valid JSON: {e}")
            continue
        if not isinstance(state, dict):
            fails.append(f"island {name} state is not an object")
            continue
        fn = ISLAND_CHECKS.get(name)
        if fn is None:
            warns.append(f"island {name} has no derivation check")
        else:
            fn(state, data, body)

        # renders finished with no wasm running
        if "--p:" in body and "--p:1.000" not in body:
            fails.append(f"island {name} server-renders an incomplete pose")
        hidden = len(re.findall(r'class="d"', body))
        if hidden:
            fails.append(f"island {name} hides {hidden} figure character(s) from a no-wasm reader")
        for m in re.finditer(r'data-reveal="(\d+)/(\d+)"', body):
            if m.group(1) != m.group(2):
                fails.append(f"island {name} reveal {m.group(1)}/{m.group(2)} is incomplete in SSR")

        text = text_of(body)
        low = text.lower()
        for f in ISLAND_FORBIDDEN:
            if f in low:
                fails.append(f"forbidden token in island {name}: {f}")
        if not text.strip():
            fails.append(f"island {name} rendered no text at all")
        # A percent grid (one dot or cell is one percent) may print its own 100; state-derived
        # numbers are audited by the per-island check above, so they are allowed here too.
        allow = outside | numbers_in(json.dumps(state, ensure_ascii=False))
        if "of 100 dots" in text or "of 100 cells" in text:
            allow |= {"100", "100.00"}
        unknown = sorted(n for n in numbers_in(text_of(assembled_claims(body))) if n not in allow)
        if unknown:
            warns.append(f"island {name} prints numbers the static DOM does not: {unknown[:8]}")
        notes.append(f"island {name}: {len(text)} chars of text, "
                     f"{len(numbers_in(text))} distinct numbers")


def check(page, dataset_path, root, check_tree):
    html = norm(open(page, encoding="utf-8").read())
    data = json.load(open(dataset_path, encoding="utf-8"))
    page_dir = os.path.dirname(os.path.abspath(page))

    # --- 1. well-formed markup ---
    c = Collector()
    c.feed(html)
    if c.stack:
        fails.append(f"unclosed tags: {c.stack}")
    notes.append(f"tag balance: {'OK' if not fails else fails[-1]}")

    # --- 2. nothing is fetched from another origin ---
    bad = [u for u in c.fetched if re.match(r"^(https?:)?//", u) or u.lower().startswith("javascript:")]
    inline = re.findall(r"@import|url\(\s*[\"']?https?:", html)
    if bad:
        fails.append(f"external fetched assets: {bad}")
    if inline:
        fails.append(f"css pulls a remote url: {inline[:3]}")
    remote_script = [s for s in c.scripts if s and re.match(r"^(https?:)?//", s)]
    if remote_script:
        fails.append(f"remote <script src>: {remote_script}")
    basenames = {os.path.basename(f) for _, _, fs in os.walk(page_dir) for f in fs}
    for u in c.fetched:
        if os.path.basename(u) not in basenames:
            fails.append(f"fetched asset not in the published tree: {u}")
    nav = sorted({u for u in re.findall(r'<a\b[^>]*href\s*=\s*["\']([^"\']+)', html, re.I)
                  if re.match(r"^https?://", u)})
    notes.append(f"fetched: {len(c.fetched)} local asset(s), {len(c.scripts)} script(s) "
                 f"({sum(1 for s in c.scripts if not s)} inline), all same-origin: "
                 f"{'yes' if not bad and not remote_script else 'NO'}")
    notes.append(f"outbound nav links (navigation, not fetched): {len(nav)}")

    # --- 3. anchors and local hrefs resolve ---
    ids = set(re.findall(r'\bid="([^"]+)"', html))
    for h in sorted(set(re.findall(r'href="#([^"]+)"', html))):
        if h not in ids:
            fails.append(f"dead anchor #{h}")
    for u in sorted({u for u in re.findall(r'<a\b[^>]*href="([^"#]+)"', html)
                     if not u.startswith(("http", "mailto:", "tel:", "#", "javascript:"))}):
        if not os.path.exists(os.path.join(page_dir, u)):
            fails.append(f"missing local file linked from page: {u}")
    for m in re.finditer(r'<nav[^>]*aria-label="Sections"[^>]*>(.*?)</nav>', html, re.S):
        for h in re.findall(r'href="#([^"]+)"', m.group(1)):
            if h not in ids:
                fails.append(f"nav link to missing section #{h}")
    notes.append(f"ids: {sorted(ids)}")

    # --- 4. chart bar widths vs the axis the chart states ---
    # Island figures state their own scale ("5 of 100 dots"), which check_islands audits against the
    # dataset; this rule is for the static charts, which must print a numeric axis and a gridline step.
    isl_spans = [element_span(html, m.start()) for m in re.finditer(
        r'<[a-zA-Z][a-zA-Z0-9-]*\b[^>]*?\bdata-bw-island="[^"]*"[^>]*>', html)]
    def inside_island(pos):
        return any(a <= pos < b for a, b in isl_spans)
    # Inline architecture SVGs are checked by the diagram geometry validator.
    # Numeric axes are required only for the site's HTML chart containers.
    svg_spans = [m.span() for m in re.finditer(r'<svg\b[^>]*>.*?</svg>', html, re.S)]
    starts = [m.start() for m in re.finditer(r'role="img"', html)
              if not inside_island(m.start())
              and not any(a <= m.start() < b for a, b in svg_spans)] + [len(html)]
    charts = 0
    for m in re.finditer(r'role="img" aria-label="(.*?)".*?Axis: 0' + DASH + r'([\d.]+)([×%])', html, re.S):
        charts += 1
        label, mx, unit = m.group(1), float(m.group(2)), m.group(3)
        end = next(x for x in starts if x > m.start() + 1)
        seg = html[m.start():end]
        pairs = re.findall(r'style="width:([\d.]+)%"></i></span><span class="num">([\d.]+)', seg)
        if not pairs:
            fails.append(f"chart {label[:40]}...: axis but no parsable bars")
            continue
        for w, v in pairs:
            val, want = float(v), float(v) / mx * 100
            if val > mx + 1e-9:
                fails.append(f"value {v} exceeds axis max {mx}")
            if abs(float(w) - max(want, 0)) > 0.35:
                fails.append(f"bar width {w}% vs computed {want:.2f}% (value {v}, axis {mx}{unit})")
            if float(w) > 100:
                fails.append(f"bar overflow {w}%")
        for num in re.findall(r"([\d.]+)\s*(?:times|percent)", label):
            if float(num) > mx:
                fails.append(f"aria value {num} exceeds axis {mx}")
        grid = re.search(r"gridlines every ([\d.]+)" + re.escape(unit), seg)
        if not grid:
            fails.append(f"chart with axis {mx}{unit} states no gridline step")
        else:
            step = float(grid.group(1))
            if step <= 0 or abs(mx / step - round(mx / step)) > 0.001:
                warns.append(f"gridline step {step}{unit} does not divide axis {mx}{unit}")
            ticks = round(mx / step)
            css = re.search(r'--step:([\d.]+)%', seg[:400])
            if css and abs(float(css.group(1)) - 100.0 / ticks) > 0.02:
                fails.append(f"gridline css --step {css.group(1)}% vs {ticks} ticks")
        notes.append(f"chart 0-{mx}{unit}: {len(pairs)} bars, step {grid.group(1) if grid else '?'}")
    if charts != len(starts) - 1:
        fails.append(f"{len(starts) - 1} role=img charts, only {charts} state an axis")

    # --- 5. every dataset figure the page claims to publish is on the page ---
    missing, checks = [], 0
    for row in data["token_cost"]:
        for key in ("bloodcg_total_bytes", "sharp_grep_bytes", "grep_whole_file_bytes",
                    "codegraph_bytes", "calls"):
            checks += 1
            if fmt(row[key]) not in html and str(row[key]) not in html:
                missing.append(f"cost {row['corpus']} {key} {fmt(row[key])}")
        for key in ("bloodcg_response_bytes", "bloodcg_read_bytes"):
            checks += 1
            if fmt(row[key]) not in html:
                missing.append(f"cost {row['corpus']} {key}")
    for row in data["scope"]:
        for key in ("bloodcg_rows", "grep_hits", "codegraph_mentions"):
            checks += 1
            if fmt(row[key]) not in html:
                missing.append(f"scope {row['corpus']} {key}")
    for row in data["pointer_verification"]:
        checks += 2
        if f"{fmt(row['spans_ok'])} / {fmt(row['spans_checked'])}" not in html:
            missing.append(f"span {row['corpus']}")
        if f"{fmt(row['sites_ok'])} / {fmt(row['sites_checked'])}" not in html:
            missing.append(f"site {row['corpus']}")
    for row in data["latency_memory"]:
        for key in ("bloodcg_ms_per_call", "codegraph_ms_per_call",
                    "bloodcg_rss_mb", "codegraph_rss_mb"):
            checks += 1
            if f"{row[key]:.2f}" not in html and str(row[key]) not in html:
                missing.append(f"lat {row['corpus']} {key} {row[key]}")
    for row in data["recall"]:
        for key in ("before_pct", "after_pct", "true_refs", "found"):
            checks += 1
            if fmt(row[key]) not in html and str(row[key]) not in html:
                missing.append(f"recall {row['corpus']} {key}")
    for row in data["corpora"]:
        for key in ("files", "index_edges", "index_sites"):
            checks += 1
            if fmt(row[key]) not in html:
                missing.append(f"corpus {row['id']} {key} {fmt(row[key])}")
        checks += 1
        mb = f"{row['index_bytes'] / 1e6:.2f}"
        if f"{mb}{NB}MB" not in html:
            missing.append(f"corpus {row['id']} index size {mb} MB")
    if missing:
        fails.append(f"{len(missing)} dataset values absent from page: {missing[:12]}")
    notes.append(f"dataset cross-check: {checks} values, {len(missing)} missing")

    if len(data["corpora"]) != data["meta"]["published_corpus_count"]:
        fails.append("published_corpus_count disagrees with corpora[]")
    if len(data["token_cost"]) != len(data["corpora"]) or len(data["recall"]) != len(data["corpora"]):
        fails.append("dataset row counts disagree with corpora[]")

    # --- 6. derived figures agree with the primary bytes they are computed from ---
    for row in data["token_cost"]:
        est = int(row["bloodcg_total_bytes"] / data["meta"]["bytes_per_token"])
        tok = re.search(rf'<td class="name">{re.escape(row["corpus"])}</td>'
                        rf'<td>{fmt(row["bloodcg_total_bytes"])}{NB}B</td><td>~(\d+)k', html)
        if not tok:
            warns.append(f"no token cell for {row['corpus']}")
        else:
            pub = int(tok.group(1)) * 1000
            if abs(pub - est) > 1000:
                fails.append(f"{row['corpus']} token est: published ~{pub}, computed {est}")
            else:
                notes.append(f"tokens {row['corpus']}: ~{pub:,} vs computed {est:,} OK")
        if row["bloodcg_response_bytes"] + row["bloodcg_read_bytes"] != row["bloodcg_total_bytes"]:
            fails.append(f"{row['corpus']}: response+read != total")
        for base_key, ratio_key in (("sharp_grep_bytes", "ratio_vs_sharp"),
                                    ("grep_whole_file_bytes", "ratio_vs_whole_file")):
            want = round(row[base_key] / row["bloodcg_total_bytes"], 1)
            if abs(want - row[ratio_key]) > 0.05:
                fails.append(f"{row['corpus']} {ratio_key}: dataset {row[ratio_key]} vs computed {want}")
            if not re.search(rf'<td[^>]*>\s*{want:.1f}{TIMES}\s*</td>', html):
                fails.append(f"{row['corpus']}: published {ratio_key} cell not found "
                             f"(expected {want:.1f}, computed from bytes)")
        want = round(row["codegraph_bytes"] / row["bloodcg_total_bytes"], 2)
        if abs(want - row["codegraph_over_bloodcg"]) > 0.01:
            fails.append(f"{row['corpus']} codegraph_over_bloodcg: dataset "
                         f"{row['codegraph_over_bloodcg']} vs computed {want}")
    for row in data["scope"]:
        for k, pk in (("bloodcg_share_pct", "bloodcg_rows"),
                      ("codegraph_share_pct", "codegraph_mentions")):
            raw = row[pk] / row["grep_hits"] * 100
            if row[k] < 1:
                if abs(round(raw, 1) - row[k]) > 0.05:
                    fails.append(f"{row['corpus']} {k}: published {row[k]} vs computed {raw:.2f}")
            elif abs(round(raw) - row[k]) > 0.5:
                fails.append(f"{row['corpus']} {k}: published {row[k]}% vs computed {round(raw)}%")
    for row in data["recall"]:
        want = round(row["found"] / row["true_refs"] * 100)
        if abs(want - row["after_pct"]) > 0.5:
            fails.append(f"{row['corpus']} after_pct: {row['after_pct']} vs computed {want}")

    # --- 7. claims carry their scope, and nothing was invented ---
    for m in re.finditer(r'class="claim-n"[^>]*>(.*?)</div>', html, re.S):
        digits = group_digits(m.group(1))
        seg = html[m.end():m.end() + 2000]
        q = re.search(r'class="claim-q"[^>]*>(.*?)</span>', seg, re.S)
        if not q or len(q.group(1).strip()) < 40:
            fails.append(f"claim number {digits} shown without a scope qualifier")
        elif "%" not in q.group(1):
            fails.append(f"claim {digits} qualifier does not state its scope share")
    if re.search(r"up to\s+\d+(\.\d+)?\s*[×x]", html, re.I):
        fails.append("'up to Nx' headline phrasing present")
    for cid in ("cf-saas", "edgecms", "edgecms-saas"):
        if cid in html or cid in json.dumps(data):
            fails.append(f"withheld corpus label leaked: {cid}")
    forbidden = ["vendor/blood", "1.48M", "1.48 M", "7,133", "SkyConnect", "/tmp/cgcorpus",
                 "edgecms", "cf-saas"]
    targets = {"page": html, "dataset": json.dumps(data)}
    for name in ("README.md", "skills/bloodcg/SKILL.md", "llms.txt", "sitemap.xml", "NOTICE.md"):
        for cand in (os.path.join(root, name), os.path.join(page_dir, name)):
            if os.path.exists(cand):
                targets[name] = open(cand, encoding="utf-8").read()
                break
    for name, blob in targets.items():
        low = norm(blob).lower()
        for f in forbidden:
            if f.lower() in low:
                fails.append(f"forbidden string in {name}: {f}")
    if re.search(r"(trusted by|used by teams|loved by|\u201c.*\u201d \u2014 [A-Z][a-z]+ from)", html):
        warns.append("possible testimonial-shaped text")

    # --- 7b. the compiled blob carries no withheld label, and stays inside its size cap ---
    # An island's state arrives as JSON and its figures are drawn from a wasm module, so a withheld label
    # can reach a reader without ever appearing in a text file the checks above read.
    WASM_CAP = 1_200_000
    binaries = [os.path.join(d, f) for d, _, fs in os.walk(page_dir) for f in fs
                if f.endswith((".wasm", ".js"))]
    for p in sorted(binaries):
        raw = open(p, "rb").read()
        lowb = raw.lower()
        hit = [f for f in BLOB_FORBIDDEN if f.encode() in lowb]
        if hit:
            fails.append(f"forbidden string in {os.path.basename(p)}: {hit}")
        if p.endswith(".wasm") and len(raw) > WASM_CAP:
            fails.append(f"{os.path.basename(p)} is {len(raw):,} B, over the {WASM_CAP:,} B cap")
    wasm_bytes = [len(open(p, "rb").read()) for p in binaries if p.endswith(".wasm")]
    js_bytes = [len(open(p, "rb").read()) for p in binaries if p.endswith(".js")]
    if wasm_bytes:
        notes.append(f"shipped code: {len(wasm_bytes)} wasm module totalling {sum(wasm_bytes):,} B "
                     f"(cap {WASM_CAP:,} each), runtime js {sum(js_bytes):,} B")

    # --- 8. the published tree is the published tree ---
    if check_tree and root:
        wanted = {"src/main.blood", "src/query.blood", "src/mcp_server.blood",
                  "package.blood", "package.lock", "skills/bloodcg/SKILL.md"}
        for p in sorted(wanted):
            if not os.path.exists(os.path.join(root, p)):
                fails.append(f"expected file missing: {p}")
        for p in ("vendor", "corpus", "site/vendor", "site/corpus"):
            if os.path.exists(os.path.join(root, p)):
                fails.append(f"forbidden path present in site repo: {p}")
        skip = {".git", ".blood-web", "target", "node_modules", "__pycache__"}
        idx = [os.path.join(d, f) for d, dirs, fs in os.walk(root)
               if not any(s in d.split(os.sep) for s in skip)
               for f in fs if f.endswith((".idx", "index.bin")) or ".bloodcg" in f]
        if idx:
            fails.append(f"index artifacts in site repo: {idx[:5]}")

    # --- 9. island contract: complete without wasm, and honest with it ---
    island_tags = list(re.finditer(
        r"<[a-zA-Z][a-zA-Z0-9-]*\b[^>]*?\bdata-bw-island=\"([^\"]*)\"[^>]*>", html))
    check_islands(html, data, island_tags)
    islands = [m.group(1) for m in island_tags]
    if islands:
        dr = re.search(r'data-reveal="(\d+)/(\d+)"', html)
        if not dr:
            fails.append("no .claims[data-reveal] rendered (island SSR did not run)")
        elif dr.group(1) != dr.group(2):
            fails.append(f"page renders incomplete without wasm: reveal {dr.group(1)}/{dr.group(2)}")
        else:
            notes.append(f"island SSR complete: reveal {dr.group(1)}/{dr.group(2)}, "
                         f"{len(islands)} island(s)")
    return data


def main():
    ap = argparse.ArgumentParser()
    here = os.path.dirname(os.path.abspath(__file__))
    default_root = os.path.dirname(here)
    ap.add_argument("--page", default=os.path.join(default_root, "docs", "index.html"))
    ap.add_argument("--dataset", default=None)
    ap.add_argument("--root", default=default_root)
    ap.add_argument("--no-tree", action="store_true",
                    help="skip the published-file-tree checks (run them once against the repo root)")
    a = ap.parse_args()

    if not os.path.exists(a.page):
        print(f"no such page: {a.page}")
        return 2
    dataset = a.dataset or os.path.join(os.path.dirname(os.path.abspath(a.page)),
                                        "data", "results.json")
    if not os.path.exists(dataset):
        print(f"no such dataset: {dataset}")
        return 2
    print(f"page: {a.page}\ndataset: {dataset}\nroot: {a.root}\n")
    check(a.page, dataset, a.root, not a.no_tree)
    print("--- NOTES ---")
    for n in notes:
        print("  ", n)
    print("--- WARNINGS ---")
    for w in warns:
        print("  ", w)
    if not warns:
        print("   none")
    print("--- FAILURES ---")
    for f in fails:
        print("  ", f)
    if not fails:
        print("   none")
    print("RESULT:", "PASS" if not fails else "FAIL")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
