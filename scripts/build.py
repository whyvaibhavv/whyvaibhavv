#!/usr/bin/env python3
"""Reprint the profile.

Fetches public GitHub data, renders every SVG in assets/generated, and writes
README.md from README.template.md. Standard library only.

    GITHUB_TOKEN=... python3 scripts/build.py

Without a token (or if the API is down) it falls back to data/snapshot.json,
so a bad day at GitHub never breaks the page.
"""
import base64
import datetime as dt
import html
import json
import math
import os
import sys
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "assets", "generated")
SNAPSHOT = os.path.join(ROOT, "data", "snapshot.json")

TONER, PAPER, HI, PINK, BLUE = "#0D0D0D", "#EEEAE0", "#E4FF3D", "#FF3EA5", "#2B3BFF"
DARK_EDGE = "#3b3f46"

FONTS = {
    "anton": ("Anton", 400, "normal", "anton.woff2"),
    "mono": ("Space Mono", 400, "normal", "space-mono-400.woff2"),
    "monob": ("Space Mono", 700, "normal", "space-mono-700.woff2"),
    "serif": ("Instrument Serif", 400, "italic", "instrument-serif-italic.woff2"),
}

BASE_CSS = (
    ".a{font-family:'Anton',Impact,sans-serif}"
    ".m{font-family:'Space Mono',monospace}"
    ".b{font-weight:700}"
    ".s{font-family:'Instrument Serif',Georgia,serif;font-style:italic}"
    "@media (prefers-reduced-motion:reduce){*{animation:none!important}}"
)

MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


# ---------------------------------------------------------------- data


def api(url, body=None):
    token = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        raise RuntimeError("no GITHUB_TOKEN")
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "profile-reprint",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def graphql(query):
    res = api("https://api.github.com/graphql", {"query": query})
    if res.get("errors"):
        raise RuntimeError(res["errors"])
    return res["data"]


def search_commits(q, per_page=1):
    qs = urllib.parse.urlencode({"q": q, "sort": "author-date", "order": "desc", "per_page": per_page})
    return api(f"https://api.github.com/search/commits?{qs}")


def fetch(cfg):
    login = cfg["login"]
    now = dt.datetime.now(dt.timezone.utc)
    u = graphql(
        """query { user(login: "%s") {
          databaseId createdAt followers { totalCount }
          repositories(first: 100, ownerAffiliations: OWNER, privacy: PUBLIC, orderBy: {field: CREATED_AT, direction: DESC}) {
            totalCount nodes { name isFork stargazerCount createdAt description url primaryLanguage { name } }
          }
          contributionsCollection { contributionCalendar { totalContributions weeks { contributionDays { date contributionCount } } } }
        } }"""
        % login
    )["user"]
    created = dt.datetime.fromisoformat(u["createdAt"].replace("Z", "+00:00"))
    years = range(created.year, now.year + 1)
    aliases = " ".join(
        f'y{y}: contributionsCollection(from: "{y}-01-01T00:00:00Z", to: "{y}-12-31T23:59:59Z") '
        "{ contributionCalendar { totalContributions } }"
        for y in years
    )
    yearly = graphql(f'query {{ user(login: "{login}") {{ {aliases} }} }}')["user"]
    per_year = {y: yearly[f"y{y}"]["contributionCalendar"]["totalContributions"] for y in years}

    repos = u["repositories"]["nodes"]
    own = [r for r in repos if not r["isFork"]]
    skip = {login.lower(), cfg["exhibit_a"]["repo"].lower()}
    skip |= {r.lower() for r in cfg.get("latest_drop", {}).get("exclude", [])}
    drop = next((r for r in own if r["name"].lower() not in skip), None)

    recent = search_commits(f"author:{login}", per_page=100)
    coauth = search_commits(f"author:{login} co-authored-by")["total_count"]
    items = recent["items"]
    last = items[0] if items else None

    cal = u["contributionsCollection"]["contributionCalendar"]
    return {
        "fetched_at": now.isoformat(timespec="seconds"),
        "user_id": u["databaseId"],
        "created_at": u["createdAt"],
        "followers": u["followers"]["totalCount"],
        "public_repos": u["repositories"]["totalCount"],
        "stars": sum(r["stargazerCount"] for r in own),
        "contrib_by_year": {str(k): v for k, v in per_year.items()},
        "contrib_last_year": cal["totalContributions"],
        "calendar": [[d["date"], d["contributionCount"]] for w in cal["weeks"] for d in w["contributionDays"]],
        "commit_total": recent["total_count"],
        "coauthored": coauth,
        "commit_hours": [int(i["commit"]["author"]["date"][11:13]) for i in items],
        "last_seen": {"repo": last["repository"]["name"], "date": last["commit"]["author"]["date"]} if last else None,
        "latest_drop": {
            "name": drop["name"],
            "description": drop["description"] or "",
            "url": drop["url"],
            "language": (drop["primaryLanguage"] or {}).get("name") or "",
            "created_at": drop["createdAt"],
        }
        if drop
        else None,
    }


def load_data(cfg):
    try:
        data = fetch(cfg)
        os.makedirs(os.path.dirname(SNAPSHOT), exist_ok=True)
        with open(SNAPSHOT, "w") as f:
            json.dump(data, f, indent=1)
        print("fetched fresh data")
        return data
    except Exception as e:  # noqa: BLE001
        print(f"fetch failed ({e}); using snapshot", file=sys.stderr)
        if not os.path.exists(SNAPSHOT):
            sys.exit("no snapshot to fall back to")
        with open(SNAPSHOT) as f:
            return json.load(f)


def derive(cfg, d, today):
    total = sum(d["contrib_by_year"].values())
    this_year = d["contrib_by_year"].get(str(today.year), 0)
    best_year = max(d["contrib_by_year"].values() or [1]) or 1
    hours = d["commit_hours"]
    night = round(100 * sum(1 for h in hours if h >= 21 or h < 5) / len(hours)) if hours else 0
    human = round(100 * (1 - d["coauthored"] / d["commit_total"])) if d["commit_total"] else 100
    bounty = total * 4096 + d["stars"] * 128_000 + d["followers"] * 64_000 + d["public_repos"] * 32_000
    created = dt.date.fromisoformat(d["created_at"][:10])
    crimes = cfg["crimes"]
    last = d.get("last_seen")
    last_txt = ""
    if last:
        ld = dt.date.fromisoformat(last["date"][:10])
        last_txt = f"pushing to {last['repo']}, {ld.day:02d} {MONTHS[ld.month - 1]} {ld.year}"
    return {
        "total": total,
        "this_year": this_year,
        "best_year": best_year,
        "night": night,
        "human": human,
        "bounty": bounty,
        "crime": crimes[today.toordinal() % len(crimes)],
        "poster_no": (today - created).days,
        "opened": f"{created.day:02d} {MONTHS[created.month - 1].upper()} {created.year}",
        "today": f"{today.day:02d} {MONTHS[today.month - 1].upper()} {today.year}",
        "last_seen": last_txt,
    }


# ---------------------------------------------------------------- svg helpers


def esc(s):
    return html.escape(str(s), quote=True)


def font_css(keys):
    out = []
    for k in keys:
        fam, wt, style, fn = FONTS[k]
        with open(os.path.join(ROOT, "assets", "fonts", fn), "rb") as f:
            b64 = base64.b64encode(f.read()).decode()
        out.append(
            f"@font-face{{font-family:'{fam}';font-weight:{wt};font-style:{style};"
            f"src:url(data:font/woff2;base64,{b64}) format('woff2')}}"
        )
    return "".join(out)


def doc(w, h, title, fonts, css, defs, body):
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
        f'role="img" aria-label="{esc(title)}"><title>{esc(title)}</title>'
        f"<style>{font_css(fonts)}{BASE_CSS}{css}</style><defs>{defs}</defs>{body}</svg>"
    )


def t(x, y, s, cls, size, fill, anchor="start", ls=0, extra=""):
    a = f' text-anchor="{anchor}"' if anchor != "start" else ""
    sp = f' letter-spacing="{ls}"' if ls else ""
    return f'<text x="{x:g}" y="{y:g}" class="{cls}" font-size="{size}" fill="{fill}"{a}{sp}{extra}>{esc(s)}</text>'


def wrap(s, n):
    lines, cur = [], ""
    for word in s.split():
        if cur and len(cur) + 1 + len(word) > n:
            lines.append(cur)
            cur = word
        else:
            cur = f"{cur} {word}".strip()
    if cur:
        lines.append(cur)
    return lines


def speckle(fid, color, cut, gain, seed, freq=0.9):
    r, g, b = (int(color[i : i + 2], 16) / 255 for i in (1, 3, 5))
    return (
        f'<filter id="{fid}" x="0" y="0" width="100%" height="100%">'
        f'<feTurbulence type="fractalNoise" baseFrequency="{freq}" numOctaves="2" seed="{seed}" stitchTiles="stitch"/>'
        f'<feColorMatrix values="0 0 0 0 {r:.3f} 0 0 0 0 {g:.3f} 0 0 0 0 {b:.3f} 0 0 0 -{gain} {gain * cut:.3f}"/>'
        "</filter>"
    )


def sheet(x, y, w, h, fill, theme, rx=6, edge=None):
    if theme == "light":
        return (
            f'<rect x="{x + 7}" y="{y + 7}" width="{w}" height="{h}" rx="{rx}" fill="{TONER}"/>'
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" stroke="{TONER}" stroke-width="2.5"/>'
        )
    stroke = f' stroke="{edge}" stroke-width="1.5"' if edge else ""
    return (
        f'<rect x="{x + 6}" y="{y + 9}" width="{w}" height="{h}" rx="{rx}" fill="#000" opacity=".5"/>'
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}"{stroke}/>'
    )


def wear(x, y, w, h, rx, ink, paper):
    """Photocopier texture: toner dust plus worn-out ink, clipped to the sheet."""
    return (
        f'<clipPath id="wc"><rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}"/></clipPath>'
        f'<g clip-path="url(#wc)"><rect x="{x}" y="{y}" width="{w}" height="{h}" filter="url(#dust)" opacity=".5"/>'
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" filter="url(#worn)" opacity=".55"/></g>'
    ), speckle("dust", ink, 0.30, 9, 3) + speckle("worn", paper, 0.31, 9, 11, 1.4)


JITTER_CSS = (
    ".jit{animation:jit 6s steps(1) infinite}"
    "@keyframes jit{0%{transform:translate(3px,2px)}47%{transform:translate(1.5px,3.2px)}"
    "50%{transform:translate(3.6px,1px)}53%{transform:translate(3px,2px)}}"
)


# ---------------------------------------------------------------- pieces


def portrait_dots(box):
    with open(os.path.join(ROOT, "assets", "portrait.txt")) as f:
        grid = [[int(r[i : i + 2], 16) for i in range(0, len(r), 2)] for r in f.read().split()]
    n = len(grid)
    cell = box / n
    flat = sorted(v for r in grid for v in r)
    lo, hi = flat[int(len(flat) * 0.02)], flat[int(len(flat) * 0.98)]
    buckets = {}
    for yy in range(n):
        for xx in range(n):
            v = min(1, max(0, (grid[yy][xx] - lo) / max(1, hi - lo)))
            v = v * v * (3 - 2 * v)
            dist = math.hypot((xx - n * 0.5) / n, (yy - n * 0.45) / n)
            v *= max(0, 1 - max(0, dist - 0.3) * 2.2)
            r = cell / 2 * 1.2 * math.sqrt(1 - v)
            if r < 0.3:
                continue
            rq = round(r * 4) / 4
            cx = xx * cell + cell / 2 + (cell / 2 if yy % 2 else 0)
            cy = yy * cell + cell / 2
            buckets.setdefault(rq, []).append(f"M{cx:.1f} {cy:.1f}h0")
    return "".join(f'<path stroke-width="{rq * 2:g}" d="{"".join(s)}"/>' for rq, s in sorted(buckets.items()))


def odometer(value, x, y, size, fill):
    s = f"{value:,}"
    slot, comma, lh = size * 0.5, size * 0.24, size * 1.25
    parts, css = [], []
    cx, i = x, 0
    for ch in s:
        if ch.isdigit():
            start = y - int(ch) * lh
            final = y - (10 + int(ch)) * lh
            col = "".join(f'<text x="{slot / 2:.1f}" y="{k * lh:.1f}" text-anchor="middle">{k % 10}</text>' for k in range(20))
            css.append(
                f"@keyframes od{i}{{from{{transform:translate({cx:.1f}px,{start:.1f}px)}}"
                f"to{{transform:translate({cx:.1f}px,{final:.1f}px)}}}}"
                f".od{i}{{animation:od{i} {1.3 + i * 0.14:.2f}s cubic-bezier(.15,.75,.1,1) .4s both}}"
            )
            parts.append(f'<g class="od{i}" transform="translate({cx:.1f} {final:.1f})">{col}</g>')
            cx += slot
            i += 1
        else:
            parts.append(f'<text x="{cx + comma / 2:.1f}" y="{y:.1f}" text-anchor="middle">{ch}</text>')
            cx += comma
    width = cx - x
    clip = f'<clipPath id="odc"><rect x="{x - 4:.1f}" y="{y - size * 0.86:.1f}" width="{width + 8:.1f}" height="{size * 0.98:.1f}"/></clipPath>'
    body = f'<g clip-path="url(#odc)" class="a" font-size="{size}" fill="{fill}">{"".join(parts)}</g>'
    return body, clip, "".join(css), width


def poster(cfg, v, theme):
    W, H = 600, 1078
    X, Y, SW, SH = 36, 44, 528, 990
    cx = SW / 2
    box, bx, by = 340, (SW - 340) / 2, 238

    dots = portrait_dots(box)
    od_body, od_clip, od_css, od_w = odometer(v["bounty"], 0, 0, 64, TONER)
    tokens_w = 6 * 0.43 * 30
    group_w = od_w + 12 + tokens_w
    gx = cx - group_w / 2
    wear_svg, wear_defs = wear(0, 0, SW, SH, 6, TONER, PAPER)

    crime_lines = wrap(v["crime"], 36)
    crime_svg = "".join(
        t(cx, 910 + i * 30, ln, "s", 28, TONER, "middle") for i, ln in enumerate(crime_lines)
    )
    issued = cfg["issued_by"].upper()

    defs = (
        f'<g id="pd" fill="none" stroke-linecap="round">{dots}</g>'
        f'<clipPath id="pc"><rect width="{box}" height="{box}"/></clipPath>'
        f"{od_clip}{wear_defs}"
    )
    css = (
        JITTER_CSS
        + od_css
        + ".slam{transform-box:fill-box;transform-origin:center;animation:slam .4s cubic-bezier(.3,1.5,.5,1) 2.1s both}"
        "@keyframes slam{from{transform:scale(2.6);opacity:0}to{transform:scale(1);opacity:.94}}"
    )
    stamp = (
        f'<g transform="translate({bx + box - 40} {by + box - 18}) rotate(-11)"><g class="slam">'
        f'<rect x="-116" y="-31" width="232" height="62" rx="4" fill="{PAPER}" fill-opacity=".55" stroke="{PINK}" stroke-width="4.5"/>'
        f'<rect x="-107" y="-22" width="214" height="44" rx="2" fill="none" stroke="{PINK}" stroke-width="1.5"/>'
        f'{t(0, 8, "STILL AT LARGE", "m b", 22, PINK, "middle", 1.5)}</g></g>'
    )
    tapes = (
        f'<rect x="-24" y="-12" width="120" height="34" fill="{HI}" opacity=".85" transform="rotate(-32 36 5)"/>'
        f'<rect x="{SW - 96}" y="-12" width="120" height="34" fill="{HI}" opacity=".85" transform="rotate(30 {SW - 36} 5)"/>'
    )
    inner = (
        sheet(0, 0, SW, SH, PAPER, theme)
        + f'<line x1="28" y1="40" x2="122" y2="40" stroke="{TONER}" stroke-width="2"/>'
        + f'<line x1="{SW - 122}" y1="40" x2="{SW - 28}" y2="40" stroke="{TONER}" stroke-width="2"/>'
        + t(cx, 45, "BY ORDER OF THE AGENTS", "m b", 13, TONER, "middle", 3)
        + f'<g class="a" font-size="152" text-anchor="middle">'
        + f'<text x="{cx - 2}" y="191" fill="{BLUE}" opacity=".9">WANTED</text>'
        + f'<text x="{cx}" y="193" fill="{PINK}" class="jit" transform="translate(3 2)">WANTED</text>'
        + f'<text x="{cx}" y="193" fill="{TONER}">WANTED</text></g>'
        + t(cx, 222, "ALIVE, PREFERABLY ONLINE", "m b", 14, TONER, "middle", 4)
        + f'<g transform="translate({bx} {by})"><rect width="{box}" height="{box}" fill="{PAPER}"/>'
        + f'<g clip-path="url(#pc)"><use href="#pd" stroke="{PINK}" stroke-opacity=".9" class="jit" transform="translate(3 2)"/>'
        + f'<use href="#pd" stroke="{TONER}"/></g>'
        + f'<rect width="{box}" height="{box}" fill="none" stroke="{TONER}" stroke-width="4"/></g>'
        + t(cx, 668, cfg["name"].upper(), "a", 70, TONER, "middle", 1)
        + t(cx, 708, cfg["aka"], "s", 32, TONER, "middle")
        + f'<line x1="28" y1="732" x2="{SW - 28}" y2="732" stroke="{TONER}" stroke-width="3"/>'
        + f'<line x1="28" y1="738" x2="{SW - 28}" y2="738" stroke="{TONER}" stroke-width="1"/>'
        + t(cx, 768, "BOUNTY", "m b", 13, TONER, "middle", 5)
        + f'<g transform="translate({gx:.1f} 832)">{od_body}'
        + t(od_w + 12, 0, "TOKENS", "a", 30, PINK)
        + "</g>"
        + f'<line x1="60" y1="854" x2="{SW - 60}" y2="854" stroke="{TONER}" stroke-width="1.5" stroke-dasharray="2 5"/>'
        + t(cx, 880, "WANTED FOR", "m b", 11, TONER, "middle", 4)
        + crime_svg
        + f'<line x1="28" y1="952" x2="{SW - 28}" y2="952" stroke="{TONER}" stroke-width="1"/>'
        + t(28, 974, f"ISSUED BY {issued}", "m b", 10.5, TONER, ls=1)
        + t(SW - 28, 974, f"NO. {v['poster_no']} · {v['today']}", "m b", 10.5, TONER, "end", 1)
        + stamp
        + wear_svg
        + tapes
    )
    body = f'<g transform="translate({X} {Y}) rotate(-1.2 {SW / 2} {SH / 2})">{inner}</g>'
    title = f"WANTED: {cfg['name']}, {cfg['aka']}. Bounty {v['bounty']:,} tokens. Wanted for {v['crime']}."
    return doc(W, H, title, ["anton", "monob", "serif"], css, defs, body)


def case_file(cfg, d, v, theme):
    W, H = 600, 596
    X, Y, SW, SH = 20, 18, 560, 548
    L = 28
    dim = "#EEEAE0A6"
    cols = [L, L + 178, L + 356]
    stats = [
        ("NIGHT SHIFT", f"{v['night']}%", "of commits after 9pm", v["night"] / 100, HI),
        ("HUMAN-WRITTEN", f"{v['human']}%", "allegedly", v["human"] / 100, PINK),
        ("CONTRIBUTIONS", f"{v['this_year']:,}", f"this year. {v['total']:,} total.", v["this_year"] / v["best_year"], BLUE),
    ]
    s_svg = ""
    for (label, num, sub, frac, col), x in zip(stats, cols):
        s_svg += (
            t(x, 138, label, "m b", 11, dim, ls=2)
            + t(x, 196, num, "a", 56, PAPER)
            + t(x, 220, sub, "m", 11, dim)
            + f'<rect x="{x}" y="234" width="150" height="6" fill="{PAPER}" opacity=".14"/>'
            + f'<rect class="bar" x="{x}" y="234" width="{max(3, 150 * min(1, frac)):.1f}" height="6" fill="{col}"/>'
        )
    rows = [("LAST SEEN", [v["last_seen"] or "classified"]), ("ISSUED BY", [f"{cfg['issued_by']}. names withheld."])]
    rows.append(("WEAPONS OF CHOICE", wrap(", ".join(cfg["weapons"]), 46)))
    r_svg, y = "", 296
    for label, lines in rows:
        r_svg += t(L, y, label, "m b", 11, dim, ls=2)
        for i, ln in enumerate(lines):
            r_svg += t(L, y + 24 + i * 22, ln, "m", 16, PAPER)
        y += 24 + 22 * len(lines) + 18
    wear_svg, wear_defs = wear(0, 0, SW, SH, 6, PAPER, TONER)
    inner = (
        sheet(0, 0, SW, SH, TONER, theme, edge=DARK_EDGE)
        + t(L, 82, "CASE FILE", "a", 46, PAPER, ls=1)
        + t(SW - L, 58, f"NO. {d['user_id']}", "m b", 11, dim, "end", 2)
        + t(SW - L, 76, f"OPENED {v['opened']}", "m b", 11, dim, "end", 2)
        + f'<line x1="{L}" y1="104" x2="{SW - L}" y2="104" stroke="{PAPER}" stroke-opacity=".25"/>'
        + s_svg
        + f'<line x1="{L}" y1="264" x2="{SW - L}" y2="264" stroke="{PAPER}" stroke-opacity=".25"/>'
        + r_svg
        + t(L, SH - 26, "approach with caution, or a good idea.", "s", 26, HI)
        + wear_svg
    )
    css = (
        ".bar{transform-box:fill-box;transform-origin:left;animation:grow 1.4s cubic-bezier(.2,.7,.1,1) .5s both}"
        "@keyframes grow{from{transform:scaleX(0)}}"
    )
    body = f'<g transform="translate({X} {Y}) rotate(.6 {SW / 2} {SH / 2})">{inner}</g>'
    title = (
        f"Case file. Night shift {v['night']}% of commits after 9pm. Human-written {v['human']}%, allegedly. "
        f"{v['this_year']} contributions this year. Last seen {v['last_seen']}."
    )
    return doc(W, H, title, ["anton", "mono", "monob", "serif"], css, wear_defs, body)


def exhibit_a(cfg, theme):
    e = cfg["exhibit_a"]
    W, H = 600, 420
    X, Y, SW, SH = 20, 20, 560, 372
    L = 28
    tag_w = 9 * 7.4 + 22
    tag = (
        f'<rect x="{L}" y="30" width="{tag_w:.0f}" height="26" fill="{TONER}"/>'
        + t(L + 11, 48, "EXHIBIT A", "m b", 12, HI, ls=1)
        + t(L + tag_w + 12, 48, "CURRENTLY BUILDING", "m b", 12, TONER, ls=2)
    )
    title = (
        f'<g class="a" font-size="86"><text x="{L - 2}" y="145" fill="{BLUE}">{esc(e["name"])}</text>'
        f'<text x="{L}" y="147" fill="{PINK}" class="jit" transform="translate(3 2)">{esc(e["name"])}</text>'
        f'<text x="{L}" y="147" fill="{TONER}">{esc(e["name"])}</text></g>'
    )
    tag_lines = "".join(t(L, 194 + i * 30, ln, "s", 30, TONER) for i, ln in enumerate(wrap(e["tagline"], 20)))
    blurb = "".join(t(L, 262 + i * 19, ln, "m", 12.5, TONER) for i, ln in enumerate(wrap(e["blurb"], 38)))
    cards, css = "", ""
    for i, (c, x, rot) in enumerate(zip(e["cards"], (334, 382, 428), (-11, -2, 8))):
        cards += (
            f'<g transform="translate({x} 62)"><g class="fan{i}" transform="rotate({rot})">'
            f'<rect width="118" height="164" rx="9" fill="{c["bg"]}" stroke="{TONER}" stroke-width="2"/>'
            + t(10, 20, c["small"], "m b", 7.5, c["fg"], ls=0.8)
            + t(10, 100, c["big"], "a", 40, c["fg"])
            + t(10, 132, c["big2"], "a", 26, c["fg"])
            + "</g></g>"
        )
        css += (
            f".fan{i}{{transform-box:fill-box;transform-origin:50% 100%;animation:fan{i} 5s ease-in-out infinite alternate}}"
            f"@keyframes fan{i}{{from{{transform:rotate({rot}deg)}}to{{transform:rotate({rot * 1.6 + (i - 1) * 2:.1f}deg)}}}}"
        )
    bar = (
        f'<clipPath id="bc"><rect width="{SW}" height="{SH}" rx="6"/></clipPath>'
        f'<g clip-path="url(#bc)"><rect x="0" y="{SH - 62}" width="{SW}" height="62" fill="{TONER}"/></g>'
        + t(L, SH - 24, "$", "m b", 17, HI)
        + t(L + 20, SH - 24, e["command"], "m", 17, PAPER)
        + t(SW - L, SH - 25, e["url_label"].upper(), "m b", 11, HI, "end", 1)
    )
    wear_svg, wear_defs = wear(0, 0, SW, SH, 6, TONER, e["bg"])
    inner = sheet(0, 0, SW, SH, e["bg"], theme) + tag + title + tag_lines + blurb + cards + bar + wear_svg
    body = f'<g transform="translate({X} {Y}) rotate(-.5 {SW / 2} {SH / 2})">{inner}</g>'
    label = f"Exhibit A, currently building {e['name']}: {e['tagline']} Run {e['command']} or visit {e['url_label']}."
    return doc(W, H, label, ["anton", "mono", "monob", "serif"], JITTER_CSS + css, wear_defs, body)


def exhibit_b(d, theme):
    drop = d.get("latest_drop")
    if not drop:
        return None
    W, H = 600, 200
    X, Y, SW, SH = 20, 22, 560, 150
    L = 28
    name = drop["name"]
    size = min(48, int(330 / max(1, len(name) * 0.45)))
    created = dt.date.fromisoformat(drop["created_at"][:10])
    desc = drop["description"] or "no description. it speaks for itself."
    if len(desc) > 46:
        desc = desc[:45].rstrip() + "…"
    tag_w = 9 * 7.4 + 22
    wear_svg, wear_defs = wear(0, 0, SW, SH, 6, TONER, PAPER)
    inner = (
        sheet(0, 0, SW, SH, PAPER, theme)
        + f'<rect x="{L}" y="24" width="{tag_w:.0f}" height="26" fill="{PINK}"/>'
        + t(L + 11, 42, "EXHIBIT B", "m b", 12, TONER, ls=1)
        + t(L + tag_w + 12, 42, "LATEST DROP", "m b", 12, TONER, ls=2)
        + t(L, 100, name, "a", size, TONER)
        + t(L, 130, desc, "s", 22, TONER)
        + t(SW - L, 42, f"LANG  {drop['language'].upper() or 'MYSTERY'}", "m b", 11, TONER, "end", 1)
        + t(SW - L, 62, f"FILED  {MONTHS[created.month - 1].upper()} {created.year}", "m b", 11, TONER, "end", 1)
        + t(SW - L, 130, "OPEN FILE >", "m b", 11, PINK, "end", 1)
        + wear_svg
    )
    body = f'<g transform="translate({X} {Y}) rotate(-.7 {SW / 2} {SH / 2})">{inner}</g>'
    label = f"Exhibit B, latest drop: {name}. {drop['description']}"
    return doc(W, H, label, ["anton", "monob", "serif"], "", wear_defs, body)


def evidence(d, v, theme):
    W, H = 600, 272
    X, Y, SW, SH = 20, 18, 560, 224
    L = 28
    days = d["calendar"]
    weeks = math.ceil(len(days) / 7)
    first = dt.date.fromisoformat(days[0][0])
    offset = (first.weekday() + 1) % 7
    cell = (SW - 2 * L) / max(53, weeks)
    counts = sorted(c for _, c in days if c > 0)
    cap = counts[int(len(counts) * 0.9)] if counts else 1
    dots, months, seen = [], [], set()
    for i, (ds, c) in enumerate(days):
        k = i + offset
        col, row = k // 7, k % 7
        x = L + col * cell + cell / 2
        y = 70 + row * cell + cell / 2
        r = 0.9 if c == 0 else 1.5 + (cell / 2 - 1.3) * math.sqrt(min(c, cap) / cap)
        op = ' opacity=".35"' if c == 0 else ""
        dots.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.2f}"{op}/>')
        dd = dt.date.fromisoformat(ds)
        if dd.day <= 7 and (dd.year, dd.month) not in seen and row == 0:
            seen.add((dd.year, dd.month))
            months.append(t(x - cell / 2, 70 + 7 * cell + 16, MONTHS[dd.month - 1].upper(), "m b", 8.5, "#EEEAE0B3", ls=1))
    defs = (
        f'<linearGradient id="scan" x1="0" x2="1"><stop offset="0" stop-color="{PAPER}" stop-opacity="0"/>'
        f'<stop offset=".5" stop-color="{PAPER}" stop-opacity=".32"/><stop offset="1" stop-color="{PAPER}" stop-opacity="0"/></linearGradient>'
        f'<clipPath id="ec"><rect width="{SW}" height="{SH}" rx="6"/></clipPath>'
    )
    css = ".scan{animation:scan 7s linear infinite}@keyframes scan{from{transform:translateX(-120px)}to{transform:translateX(700px)}}"
    wear_svg, wear_defs = wear(0, 0, SW, SH, 6, TONER, BLUE)
    inner = (
        sheet(0, 0, SW, SH, BLUE, theme)
        + t(L, 46, "EVIDENCE · LAST 12 MONTHS", "m b", 12, PAPER, ls=2)
        + t(SW - L, 46, f"{d['contrib_last_year']:,} CONTRIBUTIONS", "m b", 12, HI, "end", 2)
        + f'<g fill="{PAPER}">{"".join(dots)}</g>'
        + "".join(months)
        + t(L, SH - 24, "every dot is a day. the big ones were probably a deadline.", "s", 21, PAPER)
        + f'<g clip-path="url(#ec)"><rect class="scan" x="0" y="0" width="90" height="{SH}" fill="url(#scan)"/></g>'
        + wear_svg
    )
    body = f'<g transform="translate({X} {Y}) rotate(.4 {SW / 2} {SH / 2})">{inner}</g>'
    label = f"Evidence: {d['contrib_last_year']} contributions in the last 12 months, drawn as halftone dots."
    return doc(W, H, label, ["monob", "serif"], css, defs + wear_defs, body)


def sticker(link):
    W, H = 232, 86
    rot = link["tilt"]
    body = (
        f'<g transform="rotate({rot} {W / 2} {H / 2})">'
        f'<rect x="17" y="15" width="200" height="58" rx="7" fill="{TONER}"/>'
        f'<rect x="12" y="10" width="200" height="58" rx="7" fill="{link["bg"]}" stroke="{TONER}" stroke-width="2.5"/>'
        + t(28, 37, link["label"], "m b", 16, link["fg"], ls=1)
        + t(28, 56, link["sub"], "m", 10.5, link["fg"])
        + "</g>"
    )
    return doc(W, H, f"{link['label']}: {link['sub']}", ["mono", "monob"], "", "", body)


# ---------------------------------------------------------------- main


def write(name, svg):
    if svg is None:
        return
    with open(os.path.join(OUT, name), "w") as f:
        f.write(svg)
    print(f"  {name:28s} {len(svg) / 1024:6.1f} KB")


def main():
    with open(os.path.join(ROOT, "profile.json")) as f:
        cfg = json.load(f)
    data = load_data(cfg)
    offset = dt.timedelta(minutes=cfg.get("utc_offset_minutes", 0))
    today = (dt.datetime.now(dt.timezone.utc) + offset).date()
    v = derive(cfg, data, today)
    show_drop = cfg.get("latest_drop", {}).get("enabled", False) and data.get("latest_drop")
    os.makedirs(OUT, exist_ok=True)
    for theme in ("dark", "light"):
        write(f"poster-{theme}.svg", poster(cfg, v, theme))
        write(f"case-file-{theme}.svg", case_file(cfg, data, v, theme))
        write(f"exhibit-a-{theme}.svg", exhibit_a(cfg, theme))
        write(f"evidence-{theme}.svg", evidence(data, v, theme))
        stale = os.path.join(OUT, f"exhibit-b-{theme}.svg")
        if show_drop:
            write(f"exhibit-b-{theme}.svg", exhibit_b(data, theme))
        elif os.path.exists(stale):
            os.remove(stale)
    for link in cfg["links"]:
        write(f"sticker-{link['id']}.svg", sticker(link))

    drop = data.get("latest_drop") or {}
    e = cfg["exhibit_a"]
    repl = {
        "{{name}}": cfg["name"],
        "{{bounty}}": f"{v['bounty']:,}",
        "{{crime}}": v["crime"],
        "{{night}}": str(v["night"]),
        "{{human}}": str(v["human"]),
        "{{this_year}}": f"{v['this_year']:,}",
        "{{exhibit_name}}": e["name"],
        "{{exhibit_url}}": e["url"],
        "{{exhibit_repo_url}}": f"https://github.com/{cfg['login']}/{e['repo']}",
        "{{exhibit_command}}": e["command"],
        "{{exhibit_tagline}}": e["tagline"],
        "{{drop_name}}": drop.get("name", ""),
        "{{drop_url}}": drop.get("url", f"https://github.com/{cfg['login']}?tab=repositories"),
    }
    links = "\n".join(
        f'  <a href="{l["url"]}"><img src="assets/generated/sticker-{l["id"]}.svg" width="172" alt="{esc(l["label"].title())}: {esc(l["sub"])}"></a>'
        for l in cfg["links"]
    )
    repl["{{stickers}}"] = links
    with open(os.path.join(ROOT, "README.template.md")) as f:
        readme = f.read()
    start, end = "<!-- latest-drop -->", "<!-- /latest-drop -->"
    if not show_drop and start in readme:
        readme = readme[: readme.index(start)] + readme[readme.index(end) + len(end) :].lstrip("\n")
    else:
        readme = readme.replace(start + "\n", "").replace(end + "\n", "")
    for k, val in repl.items():
        readme = readme.replace(k, val)
    with open(os.path.join(ROOT, "README.md"), "w") as f:
        f.write(readme)
    print("  README.md")


if __name__ == "__main__":
    main()
