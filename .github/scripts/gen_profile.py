#!/usr/bin/env python3
"""Generate stats.svg and project-*.svg profile assets from the GitHub API.

Stdlib only. Requires GITHUB_TOKEN in the environment (never printed).
Use --dry-run to fetch, build, and validate without writing any files.
"""
import argparse
import json
import os
import re
import sys
import tempfile
import textwrap
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.etree import ElementTree
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "assets" / "generated"
FONT = "'Segoe UI',Helvetica,Arial,sans-serif"

LANG_COLORS = {
    "C++": "#f34b7d",
    "Python": "#3572A5",
    "JavaScript": "#f1e05a",
    "TypeScript": "#3178c6",
    "Go": "#00ADD8",
    "CSS": "#663399",
    "HTML": "#e34c26",
    "Shell": "#89e051",
}
FALLBACK_LANG_COLOR = "#94A3B8"

PROJECTS = [
    ("project-1.svg", "StrixMacroAss", "#22D3EE"),
    ("project-2.svg", "NlwProxy", "#A78BFA"),
    ("project-3.svg", "opencode-r", "#FBBF24"),
    ("project-4.svg", "NlwMacros", "#34D399"),
]

STATS_CAP = 80 * 1024
CARD_CAP = 15 * 1024


def e(text):
    return escape(str(text), {'"': "&quot;"})


def fmt(n):
    return f"{int(n):,}"


def lang_color(name):
    return LANG_COLORS.get(name, FALLBACK_LANG_COLOR)


def http_json(method, url, token, payload=None):
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "groxzzl-profile-gen",
    }
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=60) as resp:
        body = resp.read().decode("utf-8")
    return json.loads(body) if body.strip() else {}


def fetch_graphql(token, login, now):
    to_dt = now
    from_year_dt = now - timedelta(days=365)
    heat_target = now - timedelta(days=175)
    # Sunday of the week containing heat_target (row 0 = Sunday).
    offset = (heat_target.weekday() + 1) % 7
    from_heat_dt = (heat_target - timedelta(days=offset)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )

    def iso(dt):
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    query = """
    query ViewerStats($login: String!, $fromYear: DateTime!, $fromHeat: DateTime!, $to: DateTime!) {
      user(login: $login) {
        followers { totalCount }
        repositories { totalCount }
        contributionsCollection(from: $fromYear, to: $to) {
          totalCommitContributions
          totalPullRequestContributions
          totalIssueContributions
        }
        heat: contributionsCollection(from: $fromHeat, to: $to) {
          contributionCalendar {
            weeks {
              contributionDays { date contributionCount }
            }
          }
        }
      }
    }
    """
    payload = {
        "query": query,
        "variables": {
            "login": login,
            "fromYear": iso(from_year_dt),
            "fromHeat": iso(from_heat_dt),
            "to": iso(to_dt),
        },
    }
    result = http_json("POST", "https://api.github.com/graphql", token, payload)
    if result.get("errors"):
        msgs = "; ".join(err.get("message", "unknown error") for err in result["errors"])
        raise RuntimeError(f"GraphQL error: {msgs}")
    user = (result.get("data") or {}).get("user")
    if not user:
        raise RuntimeError("GraphQL error: missing data.user")
    return user


def fetch_repos(token, login):
    repos = []
    page = 1
    while True:
        url = (
            f"https://api.github.com/users/{login}/repos"
            f"?type=owner&per_page=100&page={page}"
        )
        batch = http_json("GET", url, token)
        if not isinstance(batch, list):
            raise RuntimeError("GitHub REST error: unexpected repos response")
        repos.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    return repos


def fetch_languages(token, repos):
    totals = {}
    for repo in repos:
        owner = repo["owner"]["login"]
        name = repo["name"]
        url = f"https://api.github.com/repos/{owner}/{name}/languages"
        try:
            langs = http_json("GET", url, token)
        except Exception as exc:  # per-repo failure: warn and skip this repo
            print(f"warning: skipping languages for {owner}/{name}: {exc}", file=sys.stderr)
            continue
        if not isinstance(langs, dict):
            print(f"warning: skipping languages for {owner}/{name}: unexpected response", file=sys.stderr)
            continue
        for lang, count in langs.items():
            try:
                totals[lang] = totals.get(lang, 0) + int(count)
            except (TypeError, ValueError):
                continue
    ordered = sorted(totals.items(), key=lambda kv: (-kv[1], kv[0]))
    return ordered[:6], sum(totals.values())


def bucket_color(count):
    if count <= 0:
        return "#1E293B"
    if count <= 3:
        return "#172554"
    if count <= 7:
        return "#2563EB"
    if count <= 14:
        return "#22D3EE"
    return "#7C3AED"


def build_stats_svg(data):
    followers = data["followers"]
    stars = data["stars"]
    repos_count = data["repos_count"]
    commits = data["commits"]
    prs = data["prs"]
    issues = data["issues"]
    today = data["today"]
    updated = data["updated"]
    weeks = data["weeks"]
    top_langs = data["top_langs"]
    lang_total = data["lang_total"]

    out = []
    out.append(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 560" '
        f'font-family="{e(FONT)}">'
    )
    out.append('<rect x="8" y="8" width="1184" height="544" rx="18" fill="#0B1026" stroke="#2563EB"/>')
    out.append('<text x="56" y="58" font-size="14" letter-spacing="4" fill="#22D3EE" font-weight="700">GITHUB ACTIVITY</text>')
    out.append('<text x="1144" y="58" font-size="12" fill="#94A3B8" text-anchor="end">LAST 12 MONTHS</text>')

    counters = [
        ("FOLLOWERS", followers, 56),
        ("STARS", stars, 300),
        ("REPOSITORIES", repos_count, 544),
    ]
    for label, value, x in counters:
        out.append(
            f'<text x="{x}" y="100" font-size="34" font-weight="800" fill="#F8FAFC">{e(fmt(value))}</text>'
        )
        out.append(
            f'<text x="{x}" y="124" font-size="12" letter-spacing="2" fill="#94A3B8">{e(label)}</text>'
        )

    out.append('<rect x="56" y="140" width="1088" height="1" fill="#1E293B"/>')

    gauges = [
        ("COMMITS", commits, 1200, "#22D3EE", 210, "0.25s"),
        ("PULL REQUESTS", prs, 200, "#A78BFA", 600, "0.55s"),
        ("ISSUES", issues, 200, "#FBBF24", 990, "0.85s"),
    ]
    circ = 490.1
    for label, value, maximum, color, cx, begin in gauges:
        cy = 238
        drawn = round(min(1, value / maximum) * circ, 1) if maximum else 0.0
        out.append(f'<circle cx="{cx}" cy="{cy}" r="78" fill="none" stroke="#1E293B" stroke-width="14"/>')
        out.append(
            f'<circle cx="{cx}" cy="{cy}" r="78" fill="none" stroke="{color}" stroke-width="14" '
            f'stroke-linecap="round" transform="rotate(-90 {cx} {cy})" '
            f'stroke-dasharray="{drawn} {circ}">'
            f'<animate attributeName="stroke-dasharray" values="0 {circ};{drawn} {circ}" '
            f'dur="1.3s" begin="{begin}" calcMode="spline" keySplines="0.22 1 0.36 1" fill="freeze"/>'
            f'</circle>'
        )
        out.append(
            f'<text x="{cx}" y="{cy + 12}" font-size="36" font-weight="800" fill="#F8FAFC" '
            f'text-anchor="middle">{e(fmt(value))}</text>'
        )
        out.append(
            f'<text x="{cx}" y="340" font-size="13" letter-spacing="2" fill="#94A3B8" '
            f'text-anchor="middle">{e(label)}</text>'
        )
        out.append(
            f'<text x="{cx}" y="360" font-size="10" fill="#64748B" text-anchor="middle">LAST 12 MONTHS</text>'
        )

    # Heat river.
    out.append('<text x="56" y="394" font-size="12" letter-spacing="2" fill="#94A3B8" font-weight="700">CONTRIBUTIONS — LAST 26 WEEKS</text>')
    today_cell = None
    for week_idx, week in enumerate(weeks):
        begin = f"{week_idx * 0.035:.3f}s"
        out.append(f'<g opacity="0"><animate attributeName="opacity" values="0;1" dur="0.45s" begin="{begin}" fill="freeze"/>')
        for day in week:
            d_date = day["date"]
            count = day["count"]
            row = (d_date.weekday() + 1) % 7  # Sunday = 0
            x = 56 + week_idx * 17
            y = 408 + row * 17
            out.append(
                f'<rect x="{x}" y="{y}" width="14" height="14" rx="3" fill="{bucket_color(count)}"/>'
            )
            if d_date == today:
                today_cell = (x, y)
        out.append('</g>')
    if today_cell is not None:
        tx, ty = today_cell
        out.append(
            f'<rect x="{tx}" y="{ty}" width="14" height="14" rx="3" fill="none" stroke="#FBBF24" stroke-width="2">'
            '<animate attributeName="opacity" values="1;0.25;1" dur="1.8s" repeatCount="indefinite"/>'
            '</rect>'
        )

    # Language bar.
    out.append('<text x="600" y="394" font-size="12" letter-spacing="2" fill="#94A3B8" font-weight="700">LANGUAGES</text>')
    if lang_total > 0 and top_langs:
        widths = []
        for _name, count in top_langs:
            widths.append(max(10.0, (count / lang_total) * 544))
        total_w = sum(widths)
        if total_w > 544:
            scale = 544 / total_w
            widths = [w * scale for w in widths]
        x_cursor = 600.0
        for idx, ((name, _count), w) in enumerate(zip(top_langs, widths)):
            begin = f"{1.2 + idx * 0.08:.2f}s"
            out.append(
                f'<rect x="{x_cursor:.1f}" y="408" width="{w:.1f}" height="26" rx="3" '
                f'fill="{lang_color(name)}" opacity="0">'
                f'<animate attributeName="opacity" values="0;1" dur="0.5s" begin="{begin}" fill="freeze"/>'
                f'</rect>'
            )
            x_cursor += w
        for idx, (name, count) in enumerate(top_langs):
            col = idx % 2
            row = idx // 2
            col_x = 600 + col * 264
            baseline = 462 + row * 24
            pct = (count / lang_total) * 100 if lang_total else 0.0
            out.append(f'<circle cx="{col_x + 6}" cy="{baseline - 4}" r="5" fill="{lang_color(name)}"/>')
            out.append(
                f'<text x="{col_x + 18}" y="{baseline}" font-size="13" fill="#CBD5E1">'
                f'{e(name)} · {pct:.1f}%</text>'
            )
    else:
        out.append('<text x="600" y="440" font-size="13" fill="#94A3B8">No language data</text>')

    out.append(
        f'<text x="1144" y="540" font-size="11" fill="#64748B" text-anchor="end">'
        f'Updated {e(updated)} · GitHub API</text>'
    )
    out.append('</svg>')
    return "\n".join(out) + "\n"


def wrap_description(description):
    desc = (description or "").strip()
    if not desc:
        return ["No description provided."]
    if len(desc) > 90:
        desc = desc[:89].rstrip() + "…"
    lines = textwrap.wrap(desc, width=46)
    if not lines:
        return ["No description provided."]
    if len(lines) > 2:
        lines = [lines[0], lines[1][:45] + "…"]
    return lines[:2]


def build_card_svg(filename, display_name, accent, repo):
    if repo is None:
        print(f"warning: repository {display_name} not found; using placeholder card", file=sys.stderr)
        name = display_name
        stars = 0
        forks = 0
        language = None
        desc_lines = ["Repository data unavailable."]
    else:
        name = repo.get("name") or display_name
        stars = int(repo.get("stargazers_count") or 0)
        forks = int(repo.get("forks_count") or 0)
        language = repo.get("language")
        desc_lines = wrap_description(repo.get("description"))

    out = []
    out.append(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 560 170" '
        f'font-family="{e(FONT)}">'
    )
    out.append('<rect x="4" y="4" width="552" height="162" rx="14" fill="#0B1026" stroke="#2563EB"/>')
    out.append(
        f'<rect x="4" y="18" width="6" height="134" rx="3" fill="{accent}">'
        '<animate attributeName="height" values="0;134" dur="0.8s" begin="0.2s" '
        'calcMode="spline" keySplines="0.22 1 0.36 1" fill="freeze"/>'
        '</rect>'
    )
    out.append(f'<text x="36" y="52" font-size="24" font-weight="800" fill="#F8FAFC">{e(name)}</text>')
    out.append(
        f'<text x="532" y="52" font-size="14" fill="#94A3B8" text-anchor="end">'
        f'Stars {e(fmt(stars))} · Forks {e(fmt(forks))}</text>'
    )
    if language:
        out.append(f'<circle cx="42" cy="82" r="6" fill="{lang_color(language)}"/>')
        out.append(f'<text x="56" y="87" font-size="14" fill="#CBD5E1">{e(language)}</text>')
    for i, line in enumerate(desc_lines):
        y = 118 if i == 0 else 140
        out.append(f'<text x="36" y="{y}" font-size="14" fill="#94A3B8">{e(line)}</text>')
    out.append('</svg>')
    return "\n".join(out) + "\n"


def atomic_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def main():
    parser = argparse.ArgumentParser(description="Generate Groxzzl profile SVG assets")
    parser.add_argument("--dry-run", action="store_true", help="fetch, build, validate, print; write nothing")
    args = parser.parse_args()

    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        print("error: GITHUB_TOKEN environment variable is required", file=sys.stderr)
        return 1
    login = os.environ.get("GH_LOGIN", "Groxzzl").strip()
    if not re.fullmatch(r"[A-Za-z0-9-]+", login):
        print("error: GH_LOGIN must match ^[A-Za-z0-9-]+$", file=sys.stderr)
        return 1

    try:
        now = datetime.now(timezone.utc)
        user = fetch_graphql(token, login, now)
        repos = fetch_repos(token, login)
        top_langs, lang_total = fetch_languages(token, repos)

        followers = int((user.get("followers") or {}).get("totalCount") or 0)
        repos_count = int((user.get("repositories") or {}).get("totalCount") or 0)
        coll = user.get("contributionsCollection") or {}
        commits = int(coll.get("totalCommitContributions") or 0)
        prs = int(coll.get("totalPullRequestContributions") or 0)
        issues = int(coll.get("totalIssueContributions") or 0)
        stars = sum(int(r.get("stargazers_count") or 0) for r in repos)

        heat = user.get("heat") or {}
        weeks_raw = ((heat.get("contributionCalendar") or {}).get("weeks") or [])[-26:]
        weeks = []
        for week in weeks_raw:
            days = []
            for day in week.get("contributionDays") or []:
                try:
                    d = datetime.strptime(day["date"], "%Y-%m-%d").date()
                    c = int(day.get("contributionCount") or 0)
                except Exception:
                    continue
                days.append({"date": d, "count": c})
            weeks.append(days)

        data = {
            "followers": followers,
            "stars": stars,
            "repos_count": repos_count,
            "commits": commits,
            "prs": prs,
            "issues": issues,
            "today": now.date(),
            "updated": now.date().isoformat(),
            "weeks": weeks,
            "top_langs": top_langs,
            "lang_total": lang_total,
        }

        outputs = {}
        outputs["stats.svg"] = build_stats_svg(data)
        by_name = {r.get("name"): r for r in repos}
        for filename, display_name, accent in PROJECTS:
            outputs[filename] = build_card_svg(filename, display_name, accent, by_name.get(display_name))

        # Validate every document and enforce size caps before writing anything.
        for filename, content in outputs.items():
            try:
                ElementTree.fromstring(content)
            except ElementTree.ParseError as exc:
                raise RuntimeError(f"generated {filename} is not valid XML: {exc}") from exc
            size = len(content.encode("utf-8"))
            cap = STATS_CAP if filename == "stats.svg" else CARD_CAP
            if size >= cap:
                raise RuntimeError(f"generated {filename} is {size} bytes, exceeds cap {cap}")

        print(f"followers={followers} stars={stars} repos={repos_count} fetched_repos={len(repos)}")
        print(f"commits={commits} pull_requests={prs} issues={issues}")
        if lang_total > 0:
            lang_str = ", ".join(
                f"{name} {(count / lang_total) * 100:.1f}% ({count} bytes)"
                for name, count in top_langs
            )
        else:
            lang_str = "(none)"
        print(f"languages_total_bytes={lang_total} top={lang_str}")
        for filename, content in outputs.items():
            print(f"{filename}: {len(content.encode('utf-8'))} bytes")

        if args.dry_run:
            print("dry-run: no files written")
            return 0

        for filename, content in outputs.items():
            atomic_write(OUT_DIR / filename, content)
        print(f"wrote {len(outputs)} files to {OUT_DIR}")
        return 0
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="ignore")[:500]
        except Exception:
            pass
        print(f"error: GitHub API HTTP {exc.code}: {detail or exc.reason}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
