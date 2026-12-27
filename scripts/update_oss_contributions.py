"""Update the Open-Source Contributions section in README.md.

Queries both:
1. Standard merged external PRs (`is:pr is:merged -user:<username>`).
2. Landed `pytorch/pytorch` commits authored by `<username>`, because
   pytorchmergebot closes PRs after landing a squashed commit on `main`.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

README_PATH = Path("README.md")
START_MARKER = "<!-- OSS_CONTRIBUTIONS:START -->"
END_MARKER = "<!-- OSS_CONTRIBUTIONS:END -->"

# (shields.io display label, simpleicons logo slug, logoColor)
KNOWN_REPOS: dict[str, tuple[str, str, str]] = {
    "pytorch/pytorch": ("PyTorch", "pytorch", "EE4C2C"),
    "pytorch/executorch": ("ExecuTorch", "pytorch", "EE4C2C"),
    "pytorch/ao": ("TorchAO", "pytorch", "EE4C2C"),
    "huggingface/transformers": ("Transformers", "huggingface", "FFD21E"),
    "vllm-project/vllm": ("vLLM", "python", "CBA6F7"),
    "ggml-org/llama.cpp": ("llama.cpp", "cplusplus", "00599C"),
    "ollama/ollama": ("Ollama", "ollama", "CDD6F4"),
    "sgl-project/sglang": ("SGLang", "python", "FAB387"),
}

# Repos where PRs are closed by a mergebot after pushing squashed commits to main.
COMMIT_LANDED_REPOS = ("pytorch/pytorch",)

RESOLVED_PR_RE = re.compile(
    r"Pull Request resolved:\s*https://github\.com/([^/\s]+/[^/\s]+)/pull/(\d+)"
)
HEADLINE_PR_RE = re.compile(r"\(#(\d+)\)\s*$")


@dataclass(frozen=True)
class Contribution:
    repo: str
    number: int
    title: str
    url: str
    date: str  # YYYY-MM-DD


def _github_get(url: str, token: str | None) -> dict:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "oss-contributions-updater",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _search_all(endpoint: str, query: str, token: str | None) -> list[dict]:
    items: list[dict] = []
    page = 1
    while True:
        encoded = urllib.parse.quote(query, safe="")
        url = f"https://api.github.com/search/{endpoint}?q={encoded}&per_page=100&page={page}"
        data = _github_get(url, token)
        batch = data.get("items", [])
        items.extend(batch)
        if len(batch) < 100 or len(items) >= 1000:
            break
        page += 1
    return items


def _fetch_merged_prs(username: str, token: str | None) -> dict[tuple[str, int], Contribution]:
    query = f"author:{username} is:pr is:merged -user:{username}"
    results: dict[tuple[str, int], Contribution] = {}
    for item in _search_all("issues", query, token):
        repo_url = item.get("repository_url", "")
        if "/repos/" not in repo_url:
            continue
        repo = repo_url.split("/repos/", 1)[1]
        if repo.lower().startswith(f"{username.lower()}/"):
            continue
        number = int(item["number"])
        date = (item.get("closed_at") or item.get("updated_at") or "")[:10]
        title = (item.get("title") or "").strip()
        results[(repo, number)] = Contribution(
            repo=repo,
            number=number,
            title=title,
            url=item["html_url"],
            date=date,
        )
    return results


def _fetch_commit_landed_prs(
    username: str, token: str | None
) -> dict[tuple[str, int], Contribution]:
    results: dict[tuple[str, int], Contribution] = {}
    for repo in COMMIT_LANDED_REPOS:
        query = f"repo:{repo} author:{username}"
        for item in _search_all("commits", query, token):
            commit = item.get("commit", {})
            message = commit.get("message") or ""
            headline = message.splitlines()[0].strip() if message else ""
            match = RESOLVED_PR_RE.search(message)
            if match:
                pr_repo, pr_num = match.group(1), int(match.group(2))
            else:
                hm = HEADLINE_PR_RE.search(headline)
                if not hm:
                    continue
                pr_repo, pr_num = repo, int(hm.group(1))
            clean_title = HEADLINE_PR_RE.sub("", headline).strip()
            committer_date = (commit.get("committer", {}).get("date") or "")[:10]
            results[(pr_repo, pr_num)] = Contribution(
                repo=pr_repo,
                number=pr_num,
                title=clean_title or headline,
                url=f"https://github.com/{pr_repo}/pull/{pr_num}",
                date=committer_date,
            )
    return results


def _escape_badge_text(text: str) -> str:
    return text.replace("-", "--").replace("_", "__").replace(" ", "%20")


def _escape_md_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\r", " ").replace("\n", " ").strip()


def _badge_for_repo(repo: str, count: int, username: str) -> str:
    label, logo, logo_color = KNOWN_REPOS.get(
        repo.lower(), (repo.split("/")[-1], "github", "CDD6F4")
    )
    encoded_label = _escape_badge_text(label)
    suffix = "PR" if count == 1 else "PRs"
    encoded_msg = _escape_badge_text(f"{count} {suffix}")
    img_url = (
        f"https://img.shields.io/badge/{encoded_label}-{encoded_msg}-1E1E2E"
        f"?style=for-the-badge&labelColor=1E1E2E&color=313244"
        f"&logo={urllib.parse.quote(logo, safe='')}&logoColor={logo_color}"
    )
    if repo.lower() in COMMIT_LANDED_REPOS:
        link_url = f"https://github.com/{repo}/commits?author={username}"
    else:
        link_url = f"https://github.com/{repo}/pulls?q=is%3Apr+is%3Amerged+author%3A{username}"
    return f'<a href="{link_url}"><img src="{img_url}" alt="{label}: {count} merged" /></a>'


def render_section(contributions: list[Contribution], username: str) -> str:
    if not contributions:
        return "_No merged external contributions yet._"

    by_repo: dict[str, list[Contribution]] = defaultdict(list)
    for c in contributions:
        by_repo[c.repo].append(c)

    sorted_repos = sorted(by_repo.items(), key=lambda kv: (-len(kv[1]), kv[0].lower()))
    badges = "\n  ".join(
        _badge_for_repo(repo, len(items), username) for repo, items in sorted_repos
    )

    total = len(contributions)
    pr_word = "PR" if total == 1 else "PRs"
    rows = []
    for c in sorted(contributions, key=lambda x: (x.date, x.repo.lower(), x.number), reverse=True):
        rows.append(
            f"| {c.date} | [{c.repo}#{c.number}]({c.url}) | {_escape_md_cell(c.title)} |"
        )
    table = "\n".join(
        [
            "| Date | PR | Title |",
            "| :--- | :--- | :--- |",
            *rows,
        ]
    )

    return "\n".join(
        [
            '<p align="left">',
            f"  {badges}",
            "</p>",
            "",
            "<details>",
            f"<summary>View {total} merged/landed {pr_word}</summary>",
            "",
            table,
            "",
            "</details>",
        ]
    )


def update_readme(readme_path: Path, section: str) -> bool:
    content = readme_path.read_text(encoding="utf-8")
    pattern = re.compile(
        rf"{re.escape(START_MARKER)}.*?{re.escape(END_MARKER)}",
        re.DOTALL,
    )
    if not pattern.search(content):
        raise ValueError(f"Markers {START_MARKER} / {END_MARKER} not found in {readme_path}")
    replacement = f"{START_MARKER}\n{section}\n{END_MARKER}"
    updated = pattern.sub(lambda _: replacement, content, count=1)
    if updated == content:
        return False
    readme_path.write_text(updated, encoding="utf-8")
    return True


def main() -> int:
    username = os.environ.get("GITHUB_USERNAME", "AlienBTw").strip()
    token = os.environ.get("GITHUB_TOKEN") or None

    merged = _fetch_merged_prs(username, token)
    landed = _fetch_commit_landed_prs(username, token)
    merged.update(landed)

    contributions = list(merged.values())
    section = render_section(contributions, username)
    changed = update_readme(README_PATH, section)
    print(f"Found {len(contributions)} merged/landed external PRs; README changed={changed}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        print(f"GitHub API error {exc.code}: {body}")
        raise SystemExit(1)
