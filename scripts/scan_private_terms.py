#!/usr/bin/env python3
"""개인 식별 문자열이 저장소와 커밋 이력에 남아 있는지 검사한다.

검사할 문자열은 저장소 밖의 파일에서 한 줄에 하나씩 읽는다. 공개
저장소에 그 문자열을 적어 두면 검사 목록 자체가 유출이 되기 때문이다.
경로는 `--terms` 로 받고, 기본값은 저장소 폴더 옆의 `.private-terms.txt`
이다. 빈 줄과 `#` 로 시작하는 줄은 건너뛴다.

    python3 scripts/scan_private_terms.py              # 작업 트리만
    python3 scripts/scan_private_terms.py --history    # 모든 커밋까지

목록 파일이 없으면 검사할 문자열이 없다고 알리고 0으로 끝난다. 새
클론에는 목록 파일이 없으므로 심사자가 받아도 같은 방식으로 돌아간다.

종료 코드는 위반이 있을 때 1, 없을 때 0이다.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_TERMS = REPO.parent / ".private-terms.txt"


def read_terms(path: Path) -> list[str]:
    terms: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        term = line.strip()
        if term and not term.startswith("#"):
            terms.append(term)
    return terms


def git(*args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(REPO), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return result.stdout


def grep_tree(terms: list[str], rev: str | None = None) -> list[str]:
    args = ["grep", "-I", "-n", "-F", "--no-color"]
    for term in terms:
        args.extend(["-e", term])
    if rev:
        args.append(rev)
    args.extend(["--", "."])
    out = git(*args)
    return [line for line in out.splitlines() if line]


def grep_history(terms: list[str]) -> list[str]:
    hits: list[str] = []
    revs = git("rev-list", "--all").split()
    for rev in revs:
        for line in grep_tree(terms, rev):
            hits.append(line)
    return hits


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--terms", type=Path, default=DEFAULT_TERMS,
                        help="검사할 문자열 목록 파일 (한 줄에 하나)")
    parser.add_argument("--history", action="store_true",
                        help="작업 트리뿐 아니라 모든 커밋도 검사한다")
    args = parser.parse_args()

    if not args.terms.exists():
        print(f"목록 파일이 없습니다: {args.terms}")
        print("검사할 문자열이 없으므로 넘어갑니다.")
        return 0

    terms = read_terms(args.terms)
    if not terms:
        print(f"목록 파일이 비어 있습니다: {args.terms}")
        return 0

    print(f"검사 문자열 {len(terms)}개, 기준 {args.terms}")

    tree_hits = grep_tree(terms)
    print(f"작업 트리: {len(tree_hits)}건")
    for line in tree_hits[:20]:
        print("  ", line)

    history_hits: list[str] = []
    if args.history:
        history_hits = grep_history(terms)
        print(f"커밋 이력: {len(history_hits)}건")
        for line in history_hits[:20]:
            print("  ", line)

    if tree_hits or history_hits:
        print("\nFAIL 남아 있는 문자열이 있습니다.")
        return 1

    print("\nOK 남아 있는 문자열이 없습니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
