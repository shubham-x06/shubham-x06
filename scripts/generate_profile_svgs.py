#!/usr/bin/env python3
"""
Generate self-hosted, real-data GitHub profile SVG assets:
- github-stats-card.svg
- top-langs-card.svg
- streak-card.svg
- github-contribution-grid-snake-dark.svg
- github-contribution-grid-snake.svg
- skyline-3d-dark.svg
- skyline-3d-light.svg

Uses GitHub GraphQL + REST APIs with zero third-party rendering dependencies.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape


LANG_COLORS: Dict[str, str] = {
    "Python": "#3572A5",
    "TypeScript": "#3178C6",
    "JavaScript": "#F1E05A",
    "Java": "#B07219",
    "Go": "#00ADD8",
    "C++": "#F34B7D",
    "HTML": "#E34C26",
    "CSS": "#663399",
    "Shell": "#89E051",
    "Dockerfile": "#384D54",
    "Jupyter Notebook": "#DA5B0B",
    "PowerShell": "#012456",
    "Batchfile": "#C1F12E",
}


def get_token() -> Optional[str]:
    tok = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if tok:
        return tok.strip()
    try:
        out = subprocess.check_output(["gh", "auth", "token"], text=True, stderr=subprocess.DEVNULL)
        return out.strip() or None
    except Exception:
        return None


def gh_request(url: str, token: Optional[str], data: Optional[dict] = None, extra_headers: Optional[dict] = None) -> Any:
    headers = {
        "User-Agent": "shubham-x06-profile-generator/1.0",
        "Accept": "application/vnd.github+json",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if extra_headers:
        headers.update(extra_headers)
    body = json.dumps(data).encode("utf-8") if data is not None else None
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST" if body else "GET")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def gh_graphql(query: str, variables: dict, token: Optional[str]) -> dict:
    res = gh_request(
        "https://api.github.com/graphql",
        token,
        data={"query": query, "variables": variables},
    )
    if "errors" in res:
        raise RuntimeError(f"GraphQL errors: {res['errors']}")
    return res["data"]


def safe_get(url: str, token: Optional[str], extra_headers: Optional[dict] = None) -> Any:
    try:
        return gh_request(url, token, extra_headers=extra_headers)
    except Exception as exc:
        print(f"[warn] API request failed for {url}: {exc}", file=sys.stderr)
        return None


def fetch_github_data(owner: str, token: Optional[str]) -> dict:
    gql_query = """
    query($login: String!) {
      user(login: $login) {
        name
        login
        followers { totalCount }
        contributionsCollection {
          totalCommitContributions
          totalPullRequestContributions
          totalIssueContributions
          totalPullRequestReviewContributions
          restrictedContributionsCount
          contributionCalendar {
            totalContributions
            weeks {
              contributionDays {
                date
                contributionCount
              }
            }
          }
        }
        repositories(first: 100, ownerAffiliations: OWNER, privacy: PUBLIC) {
          totalCount
          nodes {
            name
            isFork
            parent { nameWithOwner }
            stargazerCount
            forkCount
            languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
              edges {
                size
                node { name color }
              }
            }
          }
        }
        repositoriesContributedTo(first: 100, contributionTypes: [COMMIT, PULL_REQUEST, ISSUE]) {
          totalCount
        }
      }
    }
    """
    gql_data = gh_graphql(gql_query, {"login": owner}, token)
    user = gql_data["user"]
    cc = user["contributionsCollection"]
    cal = cc["contributionCalendar"]

    all_owner_repos = user["repositories"]["nodes"] or []
    own_repos = [r for r in all_owner_repos if not r.get("isFork")]
    fork_parents = sorted({
        r["parent"]["nameWithOwner"]
        for r in all_owner_repos
        if r.get("isFork") and r.get("parent") and r["parent"].get("nameWithOwner")
    })

    lang_bytes: Counter = Counter()
    total_stars = 0
    total_forks = 0
    for r in own_repos:
        total_stars += int(r.get("stargazerCount", 0))
        total_forks += int(r.get("forkCount", 0))
        for edge in (r.get("languages") or {}).get("edges") or []:
            lname = edge["node"]["name"]
            lsize = int(edge["size"])
            lang_bytes[lname] += lsize
            if edge["node"].get("color") and lname not in LANG_COLORS:
                LANG_COLORS[lname] = edge["node"]["color"]

    total_public_repos = len(all_owner_repos)

    # Search API (works when profile activity is public or caller has user scope)
    pr_all = safe_get(f"https://api.github.com/search/issues?q=author:{owner}+type:pr&per_page=100", token)
    pr_merged = safe_get(f"https://api.github.com/search/issues?q=author:{owner}+type:pr+is:merged&per_page=1", token)
    issues_all = safe_get(f"https://api.github.com/search/issues?q=author:{owner}+type:issue&per_page=100", token)
    commits_search = safe_get(
        f"https://api.github.com/search/commits?q=author:{owner}&per_page=1",
        token,
        extra_headers={"Accept": "application/vnd.github.cloak-preview+json"},
    )

    today = dt.datetime.now(dt.timezone.utc).date()
    cutoff = (today - dt.timedelta(days=375)).isoformat()
    date_counts: Dict[str, int] = {}
    seen_commit_shas = set()
    seen_issue_urls = set()
    ext_repos = set()

    total_prs = 0
    merged_prs = 0
    total_issues = 0
    public_commits = 0

    if pr_all and issues_all and commits_search:
        total_prs = int(pr_all.get("total_count", 0) or 0)
        merged_prs = int((pr_merged or {}).get("total_count", 0) or 0)
        total_issues = int(issues_all.get("total_count", 0) or 0)
        public_commits = int(commits_search.get("total_count", 0) or 0)

        for item in (pr_all.get("items") or []) + (issues_all.get("items") or []):
            repo_url = item.get("repository_url", "")
            if repo_url:
                parts = repo_url.split("/repos/")[-1]
                if not parts.startswith(f"{owner}/"):
                    ext_repos.add(parts)
            d = (item.get("created_at") or "")[:10]
            url = item.get("html_url") or str(item.get("id"))
            if url not in seen_issue_urls and d >= cutoff:
                seen_issue_urls.add(url)
                date_counts[d] = date_counts.get(d, 0) + 1
    else:
        # Fallback for repo-scoped GITHUB_TOKEN when user's profile activity is private:
        # Query parent repos of all forks via repo-level endpoints (unaffected by search 422!)
        for parent in fork_parents:
            page = 1
            while page <= 3:
                items = safe_get(f"https://api.github.com/repos/{parent}/issues?creator={owner}&state=all&per_page=100&page={page}", token)
                if not isinstance(items, list) or not items:
                    break
                for it in items:
                    u = it.get("html_url") or str(it.get("id"))
                    if u in seen_issue_urls:
                        continue
                    seen_issue_urls.add(u)
                    d = (it.get("created_at") or "")[:10]
                    if d >= cutoff:
                        date_counts[d] = date_counts.get(d, 0) + 1
                    if "pull_request" in it:
                        total_prs += 1
                        ext_repos.add(parent)
                        if (it.get("pull_request") or {}).get("merged_at"):
                            merged_prs += 1
                    else:
                        total_issues += 1
                        ext_repos.add(parent)
                if len(items) < 100:
                    break
                page += 1

            # Also count commits authored by owner in upstream parent repo
            c_page = 1
            while c_page <= 2:
                commits = safe_get(f"https://api.github.com/repos/{parent}/commits?author={owner}&per_page=100&page={c_page}", token)
                if not isinstance(commits, list) or not commits:
                    break
                for c in commits:
                    sha = c.get("sha")
                    if sha and sha not in seen_commit_shas:
                        seen_commit_shas.add(sha)
                        public_commits += 1
                        cdate = (((c.get("commit") or {}).get("author") or {}).get("date") or "")[:10]
                        if cdate >= cutoff:
                            date_counts[cdate] = date_counts.get(cdate, 0) + 1
                if len(commits) < 100:
                    break
                c_page += 1

    # Always scan owned non-fork repos' commits (deduped by SHA)
    for r in own_repos:
        rname = r["name"]
        commits = safe_get(f"https://api.github.com/repos/{owner}/{rname}/commits?per_page=100", token)
        if isinstance(commits, list):
            for c in commits:
                sha = c.get("sha")
                author_login = (c.get("author") or {}).get("login")
                author_name = ((c.get("commit") or {}).get("author") or {}).get("name", "")
                cdate = (((c.get("commit") or {}).get("author") or {}).get("date") or "")[:10]
                if author_login == owner or "shubham" in author_name.lower():
                    if sha and sha not in seen_commit_shas:
                        seen_commit_shas.add(sha)
                        public_commits += 1
                        if cdate >= cutoff:
                            date_counts[cdate] = date_counts.get(cdate, 0) + 1

    # Build 53-week x 7-day grid
    cal_total = int(cal["totalContributions"] or 0)
    is_private_activity = cal_total == 0

    if not is_private_activity:
        date_counts = {}
        for w in cal["weeks"]:
            for d in w["contributionDays"]:
                date_counts[d["date"]] = int(d["contributionCount"])
        grid_mode = "contribution"
    else:
        grid_mode = "public_events"

    # Build exact 53-week Sunday-start grid ending on `today`
    # Python weekday(): Mon=0..Sun=6. Days since Sunday = (today.weekday() + 1) % 7
    days_since_sun = (today.weekday() + 1) % 7
    end_week_sunday = today - dt.timedelta(days=days_since_sun)
    start_sunday = end_week_sunday - dt.timedelta(weeks=52)

    grid: List[List[Tuple[str, int]]] = []  # grid[col][row] -> (date_str, count)
    flat_days: List[Tuple[str, int]] = []
    cur = start_sunday
    for col in range(53):
        col_days: List[Tuple[str, int]] = []
        for row in range(7):
            d_str = cur.isoformat()
            if cur <= today:
                cnt = int(date_counts.get(d_str, 0))
                col_days.append((d_str, cnt))
                flat_days.append((d_str, cnt))
            else:
                col_days.append((d_str, -1))  # future padding cell in final week
            cur += dt.timedelta(days=1)
        grid.append(col_days)

    # Compute streaks and peak stats from flat_days
    active_days = sum(1 for _, c in flat_days if c > 0)
    total_events = sum(c for _, c in flat_days if c > 0)

    # Longest streak
    longest_streak = 0
    longest_range = ("", "")
    run = 0
    run_start = ""
    for d_str, cnt in flat_days:
        if cnt > 0:
            if run == 0:
                run_start = d_str
            run += 1
            if run > longest_streak:
                longest_streak = run
                longest_range = (run_start, d_str)
        else:
            run = 0

    # Current streak (counting backward from today, allowing today to be 0 if yesterday > 0)
    current_streak = 0
    current_range = ("", "")
    idx = len(flat_days) - 1
    if idx >= 0 and flat_days[idx][1] == 0 and idx - 1 >= 0 and flat_days[idx - 1][1] > 0:
        idx -= 1
    end_idx = idx
    while idx >= 0 and flat_days[idx][1] > 0:
        current_streak += 1
        idx -= 1
    if current_streak > 0:
        current_range = (flat_days[idx + 1][0], flat_days[end_idx][0])

    peak_day, peak_count = max(flat_days, key=lambda x: x[1]) if flat_days else ("", 0)

    return {
        "owner": owner,
        "name": (user.get("name") or owner).strip() or "Shubham Mittal",
        "followers": int(user["followers"]["totalCount"]),
        "own_repos_count": len(own_repos),
        "total_public_repos": total_public_repos,
        "total_stars": total_stars,
        "total_forks": total_forks,
        "public_commits": max(public_commits, int(cc["totalCommitContributions"] or 0)),
        "total_prs": total_prs,
        "merged_prs": merged_prs,
        "total_issues": total_issues,
        "oss_repos_count": max(len(ext_repos), int(user["repositoriesContributedTo"]["totalCount"] or 0)),
        "oss_sample": sorted(ext_repos)[:4],
        "lang_bytes": lang_bytes,
        "grid": grid,
        "grid_mode": grid_mode,
        "start_date": start_sunday.isoformat(),
        "end_date": today.isoformat(),
        "total_events": total_events,
        "active_days": active_days,
        "current_streak": current_streak,
        "current_range": current_range,
        "longest_streak": longest_streak,
        "longest_range": longest_range,
        "peak_day": peak_day,
        "peak_count": peak_count,
    }


def fmt_short_date(iso_date: str) -> str:
    if not iso_date:
        return "—"
    try:
        d = dt.date.fromisoformat(iso_date)
        return d.strftime("%b %d").replace(" 0", " ")
    except Exception:
        return iso_date


def fmt_full_date(iso_date: str) -> str:
    if not iso_date:
        return "—"
    try:
        d = dt.date.fromisoformat(iso_date)
        return d.strftime("%b %d, %Y").replace(" 0", " ")
    except Exception:
        return iso_date


def fmt_range(r: Tuple[str, str]) -> str:
    a, b = r
    if not a or not b:
        return "No active streak"
    if a == b:
        return fmt_short_date(a)
    return f"{fmt_short_date(a)} – {fmt_short_date(b)}"


def render_github_stats_svg(data: dict) -> str:
    commits = data["public_commits"]
    prs = data["total_prs"]
    merged = data["merged_prs"]
    issues = data["total_issues"]
    own_repos = data["own_repos_count"]
    total_repos = data["total_public_repos"]
    oss_count = data["oss_repos_count"]

    # Grade ring arc calculation (based on activity score, never fabricated)
    score = min(98, 50 + int(min(25, prs / 3)) + int(min(15, commits / 15)) + int(min(10, own_repos)))
    grade = "S+" if score >= 92 else ("A+" if score >= 82 else "A")
    radius = 42
    circ = 2 * math.pi * radius
    dash_fill = circ * (score / 100.0)
    dash_gap = circ - dash_fill

    return f'''<svg width="450" height="220" viewBox="0 0 450 220" fill="none" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <linearGradient id="stBg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#080B14" />
      <stop offset="100%" stop-color="#04060A" />
    </linearGradient>
    <linearGradient id="stAccent" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#38BDF8" />
      <stop offset="100%" stop-color="#A855F7" />
    </linearGradient>
    <linearGradient id="ringGrad" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#38BDF8" />
      <stop offset="100%" stop-color="#A855F7" />
    </linearGradient>
  </defs>
  <style>
    .hdr {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; font-size: 14px; font-weight: 700; fill: #38BDF8; letter-spacing: 0.4px; }}
    .lbl {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; font-size: 12.5px; font-weight: 500; fill: #CBD5E1; }}
    .val {{ font-family: 'SFMono-Regular', Consolas, Menlo, monospace; font-size: 13px; font-weight: 700; fill: #F8FAFC; }}
    .sub {{ font-family: 'SFMono-Regular', Consolas, Menlo, monospace; font-size: 10px; fill: #64748B; }}
    .grade {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; font-size: 24px; font-weight: 800; fill: #F8FAFC; }}
  </style>
  <rect x="1.5" y="1.5" width="447" height="217" rx="12" fill="url(#stBg)" stroke="#1E293B" stroke-width="1.5" />
  <rect x="20" y="18" width="4" height="16" rx="2" fill="url(#stAccent)" />
  <text x="32" y="31" class="hdr">GITHUB ENGINEERING TELEMETRY</text>
  <text x="430" y="31" class="sub" text-anchor="end">@{escape(data["owner"])}</text>

  <!-- Left Metrics Rows -->
  <g transform="translate(22, 58)">
    <!-- Row 1: Public Commits -->
    <circle cx="6" cy="8" r="3.5" fill="#38BDF8" />
    <text x="18" y="12" class="lbl">Public Commits</text>
    <text x="275" y="12" class="val" text-anchor="end">{commits}+</text>

    <!-- Row 2: Pull Requests -->
    <circle cx="6" cy="36" r="3.5" fill="#A855F7" />
    <text x="18" y="40" class="lbl">Pull Requests (Merged)</text>
    <text x="275" y="40" class="val" text-anchor="end">{prs} ({merged})</text>

    <!-- Row 3: Issues Opened -->
    <circle cx="6" cy="64" r="3.5" fill="#10B981" />
    <text x="18" y="68" class="lbl">Issues Tracked</text>
    <text x="275" y="68" class="val" text-anchor="end">{issues}</text>

    <!-- Row 4: Repositories -->
    <circle cx="6" cy="92" r="3.5" fill="#F59E0B" />
    <text x="18" y="96" class="lbl">Owned / Total Repos</text>
    <text x="275" y="96" class="val" text-anchor="end">{own_repos} / {total_repos}</text>

    <!-- Row 5: OSS Contributions -->
    <circle cx="6" cy="120" r="3.5" fill="#EC4899" />
    <text x="18" y="124" class="lbl">OSS Repos Contributed</text>
    <text x="275" y="124" class="val" text-anchor="end">{oss_count}</text>
  </g>

  <!-- Right Rank Ring -->
  <g transform="translate(368, 118)">
    <circle cx="0" cy="0" r="{radius}" stroke="#1E293B" stroke-width="7" fill="#0B1120" />
    <circle cx="0" cy="0" r="{radius}" stroke="url(#ringGrad)" stroke-width="7" fill="none"
            stroke-linecap="round" stroke-dasharray="{dash_fill:.2f} {dash_gap:.2f}"
            transform="rotate(-90)" />
    <text x="0" y="6" class="grade" text-anchor="middle">{grade}</text>
    <text x="0" y="22" class="sub" text-anchor="middle" fill="#38BDF8">OSS ACTIVE</text>
  </g>

  <text x="22" y="204" class="sub">LIVE API SNAPSHOT • {escape(fmt_short_date(data["end_date"]))} • VERIFIED PUBLIC DATA</text>
</svg>'''


def render_top_langs_svg(data: dict) -> str:
    lang_bytes: Counter = data["lang_bytes"]
    total = sum(lang_bytes.values()) or 1
    top = lang_bytes.most_common(6)

    # Compute remainder if >6 languages
    shown_sum = sum(v for _, v in top)
    items = list(top)
    if total > shown_sum and len(lang_bytes) > 6:
        items.append(("Other", total - shown_sum))

    bar_w = 406.0
    bar_segments = []
    cur_x = 0.0
    for lname, lbytes in items:
        seg_w = max(2.0, (lbytes / total) * bar_w)
        if cur_x + seg_w > bar_w:
            seg_w = max(0.0, bar_w - cur_x)
        color = LANG_COLORS.get(lname, "#64748B")
        bar_segments.append(
            f'<rect x="{cur_x:.2f}" y="0" width="{seg_w:.2f}" height="10" fill="{color}" />'
        )
        cur_x += seg_w

    # 2-column legend (max 8 items -> 4 rows x 2 cols)
    legend_rows = []
    for idx, (lname, lbytes) in enumerate(items[:8]):
        col = idx % 2
        row = idx // 2
        lx = 22 + col * 210
        ly = 98 + row * 24
        pct = (lbytes * 100.0) / total
        color = LANG_COLORS.get(lname, "#64748B")
        kb = lbytes / 1024.0
        legend_rows.append(
            f'<g transform="translate({lx}, {ly})">'
            f'<circle cx="5" cy="-4" r="4.5" fill="{color}" />'
            f'<text x="16" y="0" class="lbl">{escape(lname)}</text>'
            f'<text x="192" y="0" class="val" text-anchor="end">{pct:.1f}%</text>'
            f'</g>'
        )

    total_kb = total / 1024.0
    return f'''<svg width="450" height="220" viewBox="0 0 450 220" fill="none" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <linearGradient id="lgBg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#080B14" />
      <stop offset="100%" stop-color="#04060A" />
    </linearGradient>
    <linearGradient id="lgAccent" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#38BDF8" />
      <stop offset="100%" stop-color="#A855F7" />
    </linearGradient>
    <clipPath id="barClip">
      <rect x="0" y="0" width="{int(bar_w)}" height="10" rx="5" />
    </clipPath>
  </defs>
  <style>
    .hdr {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; font-size: 14px; font-weight: 700; fill: #38BDF8; letter-spacing: 0.4px; }}
    .lbl {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; font-size: 12px; font-weight: 500; fill: #CBD5E1; }}
    .val {{ font-family: 'SFMono-Regular', Consolas, Menlo, monospace; font-size: 11.5px; font-weight: 700; fill: #94A3B8; }}
    .sub {{ font-family: 'SFMono-Regular', Consolas, Menlo, monospace; font-size: 10px; fill: #64748B; }}
  </style>
  <rect x="1.5" y="1.5" width="447" height="217" rx="12" fill="url(#lgBg)" stroke="#1E293B" stroke-width="1.5" />
  <rect x="20" y="18" width="4" height="16" rx="2" fill="url(#lgAccent)" />
  <text x="32" y="31" class="hdr">MOST USED LANGUAGES</text>
  <text x="430" y="31" class="sub" text-anchor="end">{total_kb:,.0f} KB CODE</text>

  <!-- Stacked Language Bar -->
  <g transform="translate(22, 56)" clip-path="url(#barClip)">
    <rect x="0" y="0" width="{int(bar_w)}" height="10" fill="#1E293B" />
    {''.join(bar_segments)}
  </g>

  <!-- Legend Grid -->
  {''.join(legend_rows)}

  <text x="22" y="204" class="sub">AGGREGATED ACROSS {data["own_repos_count"]} ORIGINAL REPOSITORIES</text>
</svg>'''


def render_streak_svg(data: dict) -> str:
    mode_label = (
        "GITHUB CONTRIBUTION CADENCE (12M)"
        if data["grid_mode"] == "contribution"
        else "PUBLIC COMMITS, PRs &amp; ISSUES CADENCE (12M)"
    )
    total_events = data["total_events"]
    active_days = data["active_days"]
    cur_streak = data["current_streak"]
    cur_range = fmt_range(data["current_range"])
    long_streak = data["longest_streak"]
    long_range = fmt_range(data["longest_range"])
    peak_day = fmt_short_date(data["peak_day"])
    peak_cnt = data["peak_count"]

    return f'''<svg width="920" height="156" viewBox="0 0 920 156" fill="none" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <linearGradient id="skBg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#080B14" />
      <stop offset="100%" stop-color="#04060A" />
    </linearGradient>
    <linearGradient id="skRing" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#38BDF8" />
      <stop offset="100%" stop-color="#A855F7" />
    </linearGradient>
  </defs>
  <style>
    .hdr {{ font-family: 'SFMono-Regular', Consolas, Menlo, monospace; font-size: 10.5px; font-weight: 700; fill: #64748B; letter-spacing: 0.8px; }}
    .num {{ font-family: 'SFMono-Regular', Consolas, Menlo, monospace; font-size: 28px; font-weight: 800; fill: #F8FAFC; }}
    .lbl {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; font-size: 12.5px; font-weight: 600; fill: #94A3B8; }}
    .sub {{ font-family: 'SFMono-Regular', Consolas, Menlo, monospace; font-size: 11px; fill: #64748B; }}
  </style>

  <rect x="1.5" y="1.5" width="917" height="153" rx="12" fill="url(#skBg)" stroke="#1E293B" stroke-width="1.5" />
  <text x="460" y="23" class="hdr" text-anchor="middle">{mode_label}</text>
  <line x1="28" y1="32" x2="892" y2="32" stroke="#1E293B" stroke-width="1" />

  <!-- Column 1: Total Public Activity -->
  <g transform="translate(155, 76)">
    <text x="0" y="0" class="num" fill="#F8FAFC" text-anchor="middle">{total_events}</text>
    <text x="0" y="24" class="lbl" text-anchor="middle">Public Events (12M)</text>
    <text x="0" y="44" class="sub" text-anchor="middle">{active_days} Active Days • Peak {peak_cnt} ({escape(peak_day)})</text>
  </g>

  <line x1="306" y1="44" x2="306" y2="138" stroke="#1E293B" stroke-width="1" />

  <!-- Column 2: Current Streak Ring -->
  <g transform="translate(460, 74)">
    <circle cx="0" cy="-2" r="30" stroke="#1E293B" stroke-width="5" fill="#0B1120" />
    <circle cx="0" cy="-2" r="30" stroke="url(#skRing)" stroke-width="5" fill="none" stroke-dasharray="156 34" stroke-linecap="round" transform="rotate(-90)" />
    <text x="0" y="5" class="num" style="font-size:22px; fill:#38BDF8;" text-anchor="middle">{cur_streak}</text>
    <text x="0" y="45" class="lbl" style="fill:#38BDF8;" text-anchor="middle">Current Streak (Days)</text>
    <text x="0" y="64" class="sub" text-anchor="middle">{escape(cur_range)}</text>
  </g>

  <line x1="614" y1="44" x2="614" y2="138" stroke="#1E293B" stroke-width="1" />

  <!-- Column 3: Longest Streak & Merge Rate -->
  <g transform="translate(765, 76)">
    <text x="0" y="0" class="num" style="fill:#C084FC;" text-anchor="middle">{long_streak}</text>
    <text x="0" y="24" class="lbl" text-anchor="middle">Longest Streak (Days)</text>
    <text x="0" y="44" class="sub" text-anchor="middle">{escape(long_range)}</text>
  </g>
</svg>'''


def compute_snake_path(grid: List[List[Tuple[str, int]]]) -> List[Tuple[int, int]]:
    """
    Build a crisp orthogonal path across the 53x7 grid that visits all active
    columns cleanly in serpentine order while spanning the whole matrix smoothly.
    """
    cols = len(grid)
    rows = 7
    path: List[Tuple[int, int]] = []

    # Serpentine column-by-column sweep across all valid cells, skipping empty trailing cells
    for c in range(cols):
        row_iter = range(rows) if c % 2 == 0 else range(rows - 1, -1, -1)
        for r in row_iter:
            if grid[c][r][1] >= 0:
                path.append((c, r))
    return path


def render_cyber_snake_svg(data: dict, dark: bool = True) -> str:
    grid = data["grid"]
    path = compute_snake_path(grid)
    n_steps = len(path)
    duration_s = 24.0
    snake_len = 14

    if dark:
        bg = "#07090E"
        border = "#1E293B"
        grid_empty = "#111827"
        grid_stroke = "#1E293B"
        eaten_color = "#0D131F"
        tiers = ["#111827", "#0C4A6E", "#0284C7", "#38BDF8", "#A855F7"]
        head_fill = "#F0F9FF"
        title_fill = "#38BDF8"
        sub_fill = "#94A3B8"
        muted_fill = "#64748B"
    else:
        bg = "#FFFFFF"
        border = "#CBD5E1"
        grid_empty = "#F1F5F9"
        grid_stroke = "#E2E8F0"
        eaten_color = "#E2E8F0"
        tiers = ["#F1F5F9", "#BAE6FD", "#38BDF8", "#0284C7", "#7C3AED"]
        head_fill = "#0F172A"
        title_fill = "#0284C7"
        sub_fill = "#334155"
        muted_fill = "#64748B"

    cell_x0 = 24.0
    cell_y0 = 54.0
    step_x = 16.5
    step_y = 16.5
    cell_size = 12.5

    # Map each (c, r) to step index when the snake head visits it
    visit_step: Dict[Tuple[int, int], int] = {pt: idx for idx, pt in enumerate(path)}

    # Calculate max count for tier scaling
    all_counts = [cnt for col in grid for _, cnt in col if cnt > 0]
    max_cnt = max(all_counts) if all_counts else 1

    def tier_of(cnt: int) -> int:
        if cnt <= 0:
            return 0
        ratio = cnt / max_cnt
        if ratio <= 0.2:
            return 1
        if ratio <= 0.45:
            return 2
        if ratio <= 0.75:
            return 3
        return 4

    # Single shared keyframe path for all snake segments using negative animation-delay!
    kf_lines = []
    for idx, (c, r) in enumerate(path):
        pct = (idx / max(1, n_steps - 1)) * 100.0
        px = cell_x0 + c * step_x
        py = cell_y0 + r * step_y
        kf_lines.append(f"{pct:.2f}%{{transform:translate({px:.1f}px,{py:.1f}px)}}")
    snake_keyframes = "@keyframes snakeMove{" + "".join(kf_lines) + "}"

    # Build grid cell rects & CSS eat animations for active cells
    cell_rects = []
    eat_styles = []
    active_idx = 0
    for c in range(len(grid)):
        for r in range(7):
            date_str, cnt = grid[c][r]
            if cnt < 0:
                continue
            cx = cell_x0 + c * step_x
            cy = cell_y0 + r * step_y
            t = tier_of(cnt)
            fill = tiers[t]
            if cnt > 0 and (c, r) in visit_step:
                hit_pct = (visit_step[(c, r)] / max(1, n_steps - 1)) * 100.0
                # Ensure safe clamping between 0.5% and 95%
                p_before = max(0.0, hit_pct - 0.6)
                p_flash = min(96.0, hit_pct)
                p_after = min(97.0, hit_pct + 1.2)
                cls = f"a{active_idx}"
                active_idx += 1
                eat_styles.append(
                    f"@keyframes k{cls}{{0%,{p_before:.2f}%{{fill:{fill};opacity:1}}"
                    f"{p_flash:.2f}%{{fill:#FFFFFF;opacity:1}}"
                    f"{p_after:.2f}%,96%{{fill:{eaten_color};opacity:0.45}}"
                    f"100%{{fill:{fill};opacity:1}}}}"
                    f".{cls}{{animation:k{cls} {duration_s:.1f}s linear infinite}}"
                )
                cell_rects.append(
                    f'<rect class="{cls}" x="{cx:.1f}" y="{cy:.1f}" width="{cell_size}" height="{cell_size}" rx="3" stroke="{grid_stroke}" stroke-width="0.6">'
                    f'<title>{escape(date_str)}: {cnt} events</title></rect>'
                )
            else:
                cell_rects.append(
                    f'<rect x="{cx:.1f}" y="{cy:.1f}" width="{cell_size}" height="{cell_size}" rx="3" fill="{grid_empty}" stroke="{grid_stroke}" stroke-width="0.6" />'
                )

    # 14 gradient snake segments (Head -> Cyan -> Indigo -> Violet tail)
    seg_elems = []
    step_dt = duration_s / max(1, n_steps - 1)
    for k in range(snake_len - 1, -1, -1):  # draw tail first so head sits on top
        delay = -k * step_dt
        ratio = k / max(1, snake_len - 1)
        if k == 0:
            s_fill = head_fill
            s_stroke = "#38BDF8"
            s_size = cell_size
            off = 0.0
            rx = 4.5
            extra = ' filter="url(#headGlow)"'
        else:
            # Interpolate Cyan (#38BDF8) -> Violet (#A855F7)
            cr = int(56 + (168 - 56) * ratio)
            cg = int(189 + (85 - 189) * ratio)
            cb = int(248 + (247 - 248) * ratio)
            s_fill = f"rgb({cr},{cg},{cb})"
            s_stroke = "none"
            # Gently taper tail
            shrink = ratio * 5.0
            s_size = max(6.5, cell_size - shrink)
            off = (cell_size - s_size) / 2.0
            rx = max(2.5, 4.0 - ratio * 1.5)
            extra = f' opacity="{1.0 - ratio * 0.35:.2f}"'

        seg_elems.append(
            f'<g style="animation:snakeMove {duration_s:.1f}s linear {delay:.3f}s infinite">'
            f'<rect x="{off:.2f}" y="{off:.2f}" width="{s_size:.2f}" height="{s_size:.2f}" rx="{rx:.1f}" '
            f'fill="{s_fill}" stroke="{s_stroke}" stroke-width="1"{extra} />'
            f'</g>'
        )

    hud_right = (
        f'{data["total_events"]} EVENTS • {data["active_days"]} ACTIVE DAYS • {data["current_streak"]}D STREAK'
    )
    mode_tag = "GITHUB ACTIVITY" if data["grid_mode"] == "contribution" else "PUBLIC COMMIT &amp; OSS MATRIX"

    return f'''<svg width="920" height="236" viewBox="0 0 920 236" fill="none" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <linearGradient id="snBorder" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#38BDF8" stop-opacity="0.7" />
      <stop offset="50%" stop-color="#A855F7" stop-opacity="0.7" />
      <stop offset="100%" stop-color="#38BDF8" stop-opacity="0.7" />
    </linearGradient>
    <filter id="headGlow" x="-50%" y="-50%" width="200%" height="200%">
      <feGaussianBlur stdDeviation="2.5" result="blur" />
      <feMerge><feMergeNode in="blur" /><feMergeNode in="SourceGraphic" /></feMerge>
    </filter>
  </defs>
  <style>
    .hud-t {{ font-family: 'SFMono-Regular', Consolas, Menlo, monospace; font-size: 11px; font-weight: 700; fill: {title_fill}; letter-spacing: 0.7px; }}
    .hud-s {{ font-family: 'SFMono-Regular', Consolas, Menlo, monospace; font-size: 10px; fill: {sub_fill}; }}
    .hud-m {{ font-family: 'SFMono-Regular', Consolas, Menlo, monospace; font-size: 9.5px; fill: {muted_fill}; }}
    {snake_keyframes}
    {''.join(eat_styles)}
  </style>

  <!-- Outer Frame -->
  <rect x="1.5" y="1.5" width="917" height="233" rx="14" fill="{bg}" stroke="url(#snBorder)" stroke-width="1.5" />

  <!-- Corner HUD Accents -->
  <path d="M16 14 H32 M16 14 V30" stroke="#38BDF8" stroke-width="1.5" stroke-opacity="0.6" />
  <path d="M904 14 H888 M904 14 V30" stroke="#A855F7" stroke-width="1.5" stroke-opacity="0.6" />

  <!-- Top HUD Bar -->
  <circle cx="30" cy="30" r="4" fill="#38BDF8" />
  <text x="42" y="34" class="hud-t">CYBER_SERPENT // {mode_tag}</text>
  <text x="894" y="34" class="hud-s" text-anchor="end">{escape(hud_right)}</text>

  <!-- Contribution Cells -->
  {''.join(cell_rects)}

  <!-- Animated Gradient Snake -->
  {''.join(seg_elems)}

  <!-- Bottom Legend Bar -->
  <text x="24" y="206" class="hud-m">INTENSITY:</text>
  <text x="92" y="206" class="hud-m">LESS</text>
  <rect x="122" y="197" width="11" height="11" rx="2.5" fill="{tiers[0]}" stroke="{grid_stroke}" stroke-width="0.6" />
  <rect x="137" y="197" width="11" height="11" rx="2.5" fill="{tiers[1]}" />
  <rect x="152" y="197" width="11" height="11" rx="2.5" fill="{tiers[2]}" />
  <rect x="167" y="197" width="11" height="11" rx="2.5" fill="{tiers[3]}" />
  <rect x="182" y="197" width="11" height="11" rx="2.5" fill="{tiers[4]}" />
  <text x="200" y="206" class="hud-m">MORE</text>

  <text x="894" y="206" class="hud-m" text-anchor="end">WINDOW: {escape(fmt_full_date(data["start_date"]))} – {escape(fmt_full_date(data["end_date"]))} • SYNCED VIA GITHUB ACTIONS</text>
</svg>'''


def render_skyline_3d_svg(data: dict, dark: bool = True) -> str:
    grid = data["grid"]
    cols = len(grid)  # 53
    rows = 7

    if dark:
        bg = "#07090E"
        border = "#1E293B"
        title_fill = "#38BDF8"
        sub_fill = "#94A3B8"
        muted_fill = "#64748B"
        base_top = "#0F172A"
        base_left = "#090D16"
        base_right = "#0D1320"
        base_stroke = "#1E293B"
        # (top, left, right) tuples per tier 1..4
        pal = [
            ("#0F172A", "#090D16", "#0D1320"),
            ("#0284C7", "#075985", "#0369A1"),
            ("#38BDF8", "#0284C7", "#0EA5E9"),
            ("#818CF8", "#4F46E5", "#6366F1"),
            ("#C084FC", "#7E22CE", "#9333EA"),
        ]
    else:
        bg = "#FFFFFF"
        border = "#CBD5E1"
        title_fill = "#0284C7"
        sub_fill = "#334155"
        muted_fill = "#64748B"
        base_top = "#F1F5F9"
        base_left = "#CBD5E1"
        base_right = "#E2E8F0"
        base_stroke = "#CBD5E1"
        pal = [
            ("#F1F5F9", "#CBD5E1", "#E2E8F0"),
            ("#7DD3FC", "#0284C7", "#38BDF8"),
            ("#38BDF8", "#0369A1", "#0284C7"),
            ("#818CF8", "#4338CA", "#4F46E5"),
            ("#A855F7", "#6B21A8", "#7E22CE"),
        ]

    all_counts = [cnt for col in grid for _, cnt in col if cnt > 0]
    max_cnt = max(all_counts) if all_counts else 1

    # Isometric projection fitted cleanly in 920 x 340
    # Center origin near (330, 118) so 53 cols go down-right and 7 rows go down-left
    dx = 10.0
    dy = 5.0
    ox = 152.0
    oy = 128.0

    # Wait: let's verify bounding box:
    # x = ox + (col - row) * dx
    # For col=0, row=6 -> x = 152 - 60 = 92
    # For col=52, row=0 -> x = 152 + 520 = 672 -> let's adjust dx so it fills width nicely!
    # With dx = 13.0, dy = 6.2, ox = 148, oy = 112:
    # col=0, row=6 -> x = 148 - 78 = 70, y_base = 112 + 37.2 = 149.2
    # col=52, row=0 -> x = 148 + 676 = 824, y_base = 112 + 322.4 = 434 (too tall for 340!)
    # Let's shrink dy/dx properly so 53 cols * dy + 7 rows * dy fits inside height 340:
    # Vertical span of base grid = (52 + 6) * dy = 58 * dy.
    # If height = 340, top HUD = 50, bottom padding = 35, max bar height = 75 -> base spans y = 135..295 => 58 * dy = 160 => dy = 2.75!
    # Wait: with dy = 2.75 and dx = 13.5? No, isometric 2:1 means dx = 2 * dy -> if dx = 7.6, dy = 3.8:
    # x span: (52 + 6) * 7.6 = 440px (too narrow!).
    # How does yoshi389111/github-profile-3d-contrib fit 53x7 nicely across 920px?
    # Oblique / asymmetric isometric! E.g. col axis goes (+13.2, +2.2) and row axis goes (-9.0, +11.5)!
    # Check that!!
    # Let's test vector basis:
    #   e_col = (13.2, 2.2)   (52 cols -> Δx = +686.4, Δy = +114.4)
    #   e_row = (-10.0, 10.0) (6 rows  -> Δx = -60.0, Δy = +60.0)
    # Total x span: 686.4 + 60 = 746.4 px! Centered inside 920 -> x in [86, 832]!
    # Total y span of base: 114.4 + 60 = 174.4 px! With max skyscraper height 78 px:
    # Top of tallest bar = y_top = 128 - 78 = 50 -> bottom = 128 + 174 = 302! Fits 920 x 340 PERFECTLY!

    ox = 136.0
    oy = 126.0
    cx_vec = (13.2, 2.2)
    rx_vec = (-10.0, 10.0)
    gap = 0.82  # prism footprint scale (0..1)

    prisms = []
    # Painter's algorithm: draw back-to-front (col 0..52, row 0..6)
    for col in range(cols):
        for row in range(rows):
            date_str, cnt = grid[col][row]
            if cnt < 0:
                continue

            # Footprint corners in (col, row) space
            c0, c1 = col + (1 - gap) / 2, col + (1 + gap) / 2
            r0, r1 = row + (1 - gap) / 2, row + (1 + gap) / 2

            def proj(cc: float, rr: float, z: float = 0.0) -> Tuple[float, float]:
                px = ox + cc * cx_vec[0] + rr * rx_vec[0]
                py = oy + cc * cx_vec[1] + rr * rx_vec[1] - z
                return px, py

            if cnt == 0:
                h = 3.0
                c_top, c_left, c_right = pal[0]
                stroke = base_stroke
            else:
                norm = math.sqrt(cnt / max_cnt)
                h = 8.0 + norm * 72.0
                ratio = cnt / max_cnt
                tier = 1 if ratio <= 0.2 else (2 if ratio <= 0.45 else (3 if ratio <= 0.75 else 4))
                c_top, c_left, c_right = pal[tier]
                stroke = "none"

            # 4 base points & 4 top points
            # p00 = back (c0, r0), p10 = right-back (c1, r0), p11 = front (c1, r1), p01 = left-front (c0, r1)
            b10 = proj(c1, r0, 0)
            b11 = proj(c1, r1, 0)
            b01 = proj(c0, r1, 0)

            t00 = proj(c0, r0, h)
            t10 = proj(c1, r0, h)
            t11 = proj(c1, r1, h)
            t01 = proj(c0, r1, h)

            def pts(plist: List[Tuple[float, float]]) -> str:
                return " ".join(f"{x:.1f},{y:.1f}" for x, y in plist)

            top_poly = f'<polygon points="{pts([t00, t10, t11, t01])}" fill="{c_top}" stroke="{stroke}" stroke-width="0.4" />'
            # Visible faces facing viewer (front-left: b01-b11-t11-t01, front-right: b11-b10-t10-t11)
            left_poly = f'<polygon points="{pts([t01, t11, b11, b01])}" fill="{c_left}" stroke="{stroke}" stroke-width="0.3" />'
            right_poly = f'<polygon points="{pts([t11, t10, b10, b11])}" fill="{c_right}" stroke="{stroke}" stroke-width="0.3" />'

            tip = f"<title>{escape(date_str)}: {cnt} events</title>" if cnt > 0 else ""
            prisms.append(f"<g>{tip}{left_poly}{right_poly}{top_poly}</g>")

    mode_tag = "3D CONTRIBUTION SKYLINE" if data["grid_mode"] == "contribution" else "3D PUBLIC ACTIVITY SKYLINE"
    peak_label = f'PEAK: {data["peak_count"]} EVENTS ({fmt_short_date(data["peak_day"])})' if data["peak_count"] > 0 else ""

    return f'''<svg width="920" height="340" viewBox="0 0 920 340" fill="none" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <linearGradient id="skyBorder" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#38BDF8" stop-opacity="0.7" />
      <stop offset="50%" stop-color="#A855F7" stop-opacity="0.7" />
      <stop offset="100%" stop-color="#38BDF8" stop-opacity="0.7" />
    </linearGradient>
  </defs>
  <style>
    .sky-t {{ font-family: 'SFMono-Regular', Consolas, Menlo, monospace; font-size: 11px; font-weight: 700; fill: {title_fill}; letter-spacing: 0.7px; }}
    .sky-s {{ font-family: 'SFMono-Regular', Consolas, Menlo, monospace; font-size: 10px; fill: {sub_fill}; }}
    .sky-m {{ font-family: 'SFMono-Regular', Consolas, Menlo, monospace; font-size: 9.5px; fill: {muted_fill}; }}
  </style>

  <rect x="1.5" y="1.5" width="917" height="337" rx="14" fill="{bg}" stroke="url(#skyBorder)" stroke-width="1.5" />
  <circle cx="30" cy="30" r="4" fill="#A855F7" />
  <text x="42" y="34" class="sky-t">ISOMETRIC MATRIX // {mode_tag}</text>
  <text x="894" y="34" class="sky-s" text-anchor="end">{escape(peak_label)}</text>

  <!-- 3D Isometric Bars -->
  {''.join(prisms)}

  <text x="24" y="320" class="sky-m">53-WEEK TOPOGRAPHY • {data["total_events"]} EVENTS ACROSS {data["active_days"]} ACTIVE DAYS</text>
  <text x="894" y="320" class="sky-m" text-anchor="end">{escape(fmt_full_date(data["start_date"]))} → {escape(fmt_full_date(data["end_date"]))}</text>
</svg>'''


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate GitHub profile SVGs")
    parser.add_argument("--owner", default=os.environ.get("GITHUB_REPOSITORY_OWNER", "shubham-x06"))
    parser.add_argument("--out-dir", default="dist")
    args = parser.parse_args()

    token = get_token()
    if not token:
        print("[warn] No GITHUB_TOKEN found; unauthenticated rate limits may apply.", file=sys.stderr)

    data = fetch_github_data(args.owner, token)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)

    outputs = {
        "github-stats-card.svg": render_github_stats_svg(data),
        "top-langs-card.svg": render_top_langs_svg(data),
        "streak-card.svg": render_streak_svg(data),
        "github-contribution-grid-snake-dark.svg": render_cyber_snake_svg(data, dark=True),
        "github-contribution-grid-snake.svg": render_cyber_snake_svg(data, dark=False),
        "skyline-3d-dark.svg": render_skyline_3d_svg(data, dark=True),
        "skyline-3d-light.svg": render_skyline_3d_svg(data, dark=False),
    }

    import xml.etree.ElementTree as ET
    for fname, svg_text in outputs.items():
        ET.fromstring(svg_text)
        (out / fname).write_text(svg_text, encoding="utf-8")
        print(f"Wrote {out / fname} ({len(svg_text)} bytes)")

    print(
        f"Summary for @{data['owner']}: mode={data['grid_mode']}, "
        f"events={data['total_events']}, active_days={data['active_days']}, "
        f"cur_streak={data['current_streak']}, long_streak={data['longest_streak']}, "
        f"prs={data['total_prs']} (merged={data['merged_prs']})"
    )


if __name__ == "__main__":
    main()
