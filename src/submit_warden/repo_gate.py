"""The commit email gate.

A public repository is readable by judges and by competitors. A commit that
carries a work address publishes it forever, and rewriting history is the
only way back. This gate reads `git log` output, finds commit authors and
committers whose address belongs to a blocked domain, and blocks the
submission path until the history is clean. The fix is prepared, never run:
a mailmap file and a reviewable rewrite script are written for the user.
"""

from __future__ import annotations

import re

DEFAULT_BLOCKED_DOMAINS = ("work-corp.example",)
NEUTRAL_EMAIL = "luke-shin-ai@users.noreply.github.com"

LOG_LINE = re.compile(r"^([0-9a-f]{7,40})\t([^\t]*)\t([^\t<]*<?([^<>\s]+@[^<>\s]+)>?)\s*$")


def parse_git_log(text: str) -> list[dict]:
    """Read `git log --format=%H%x09%an%x09%ae` output, one commit per line."""
    commits: list[dict] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        sha, name, email = parts[0].strip(), parts[1].strip(), parts[2].strip().strip("<>")
        commits.append({"sha": sha, "name": name, "email": email})
    return commits


def domain_of(email: str) -> str:
    return email.split("@", 1)[-1].lower() if "@" in email else ""


def find_offenders(commits: list[dict], blocked_domains: tuple[str, ...] = DEFAULT_BLOCKED_DOMAINS) -> list[dict]:
    offenders: list[dict] = []
    for commit in commits:
        domain = domain_of(commit["email"])
        if any(domain == blocked or domain.endswith("." + blocked) for blocked in blocked_domains):
            offenders.append({**commit, "domain": domain})
    return offenders


def build_fix_plan(offenders: list[dict]) -> dict:
    addresses = sorted({offender["email"] for offender in offenders})
    mailmap_lines = [
        "%s <%s> <%s>" % (offender["name"], NEUTRAL_EMAIL, offender["email"])
        for offender in offenders
    ]

    filters: list[str] = []
    for address in addresses:
        filters.append(
            'if [ "$GIT_AUTHOR_EMAIL" = "%s" ]; then export GIT_AUTHOR_EMAIL="%s"; fi'
            % (address, NEUTRAL_EMAIL)
        )
        filters.append(
            'if [ "$GIT_COMMITTER_EMAIL" = "%s" ]; then export GIT_COMMITTER_EMAIL="%s"; fi'
            % (address, NEUTRAL_EMAIL)
        )

    rewrite = [
        "#!/usr/bin/env bash",
        "# Prepared by Submit Warden. Review before running. This rewrites history.",
        "set -euo pipefail",
        "export FILTER_BRANCH_SQUELCH_WARNING=1",
        "git filter-branch --env-filter '",
        *filters,
        "' --tag-name-filter cat -- --all",
        "git for-each-ref --format='%(refname)' refs/original | xargs -r -n1 git update-ref -d",
        "git log --format=%ae | sort -u",
    ]
    return {
        "mailmap": "\n".join(mailmap_lines) + "\n",
        "rewrite_script": "\n".join(rewrite) + "\n",
        "addresses": addresses,
        "neutral_email": NEUTRAL_EMAIL,
    }


def gate(commits: list[dict], blocked_domains: tuple[str, ...] = DEFAULT_BLOCKED_DOMAINS) -> dict:
    offenders = find_offenders(commits, blocked_domains)
    blocked = bool(offenders)
    return {
        "blocked": blocked,
        "offenders": offenders,
        "fix": build_fix_plan(offenders) if offenders else None,
        "message": (
            "커밋 작성자 이메일에서 금지 도메인 %d건을 찾았습니다. 이력 정리 전에는 푸시와 제출 링크 생성을 막습니다."
            % len(offenders)
            if blocked
            else "커밋 작성자 이메일에 금지 도메인이 없습니다."
        ),
    }
