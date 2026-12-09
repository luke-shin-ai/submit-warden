#!/usr/bin/env python3
"""Collect a real 기업마당 (bizinfo.go.kr) corpus for the submit-warden test set.

The list and the detail pages are the site's own pages: the list is the
지원사업 공고 board (`selectSIIA200View.do`), each row links to
`selectSIIA200Detail.do?pblancId=...`. Nothing is crawled beyond those links,
one request at a time with a pause, and the raw HTML of every notice is kept so
a later run can diff against it without asking the site again.

Output (under --out, default dataset/bizinfo/<today>):
    list.jsonl              one row per announcement from the board
    notices/<id>.html       raw detail page
    notices/<id>.json       parse_bizinfo() output plus the board row
    corpus.md               human readable table with the fields we test
    testset.jsonl           validation cases (eligibility / deadline / documents)

Usage:
    python3 scripts/collect_bizinfo_corpus.py --limit 30
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
import urllib.request
import http.cookiejar
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from submit_warden.bizinfo import BizinfoParseError, parse_bizinfo  # noqa: E402

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)
ORIGIN = "https://www.bizinfo.go.kr"
LIST_URL = ORIGIN + "/sii/siia/selectSIIA200View.do?rows=15&cpage={page}"

# Phrases a notice uses to exclude an applicant. Kept as a plain keyword list on
# purpose: the point of the test set is to check that the reader keeps the
# sentence, not that a model guesses a verdict from it.
EXCLUSION_WORDS = (
    "대기업",
    "중견기업",
    "계열사",
    "중복지원",
    "중복 지원",
    "유사사업",
    "참여제한",
    "참여 제한",
    "결격",
    "지원제외",
    "지원 제외",
    "제외",
    "소급",
)


def open_site() -> urllib.request.OpenerDirector:
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    opener.addheaders = [("User-Agent", UA), ("Accept-Language", "ko-KR,ko;q=0.9")]
    return opener


def get(opener, url: str) -> str:
    with opener.open(url, timeout=45) as response:
        return response.read().decode("utf-8", "replace")


def parse_list(page_html: str) -> list[dict]:
    rows = []
    for row_html in re.findall(r"<tr>(.*?)</tr>", page_html, re.S):
        match = re.search(r"pblancId=(PBLN_\d+)", row_html)
        if not match:
            continue
        cells = [
            re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", cell)).strip()
            for cell in re.findall(r"<td[^>]*>(.*?)</td>", row_html, re.S)
        ]
        title = re.search(r'title="([^"]+)"', row_html)
        rows.append(
            {
                "no": cells[0] if cells else "",
                "field": cells[1] if len(cells) > 1 else "",
                "title": html.unescape(title.group(1).replace(" 페이지 이동", "")) if title else "",
                "period": cells[3] if len(cells) > 3 else "",
                "ministry": cells[4] if len(cells) > 4 else "",
                "agency": cells[5] if len(cells) > 5 else "",
                "posted": cells[6] if len(cells) > 6 else "",
                "views": cells[7] if len(cells) > 7 else "",
                "pblancId": match.group(1),
                "url": f"{ORIGIN}/sii/siia/selectSIIA200Detail.do?pblancId={match.group(1)}",
            }
        )
    return rows


def exclusion_hits(text: str) -> list[str]:
    found = []
    for word in EXCLUSION_WORDS:
        if word in text and word not in found:
            found.append(word)
    return found


def build_case(item: dict, notice: dict) -> dict:
    """One validation case: what the notice says and what the warden must not invent."""
    period_end = notice.get("period_end") or ""
    documents = notice.get("documents") or []
    eligibility = notice.get("eligibility") or []
    text = " ".join(
        [notice.get("summary", ""), notice.get("fields", {}).get("지원대상", "")]
    )
    return {
        "id": item["pblancId"],
        "title": notice.get("title") or item["title"],
        "url": item["url"],
        "posted": item.get("posted_at") or item["posted"],
        "period_text": notice.get("period_text") or item["period"],
        "deadline": notice.get("deadline", ""),
        "deadline_note": notice.get("deadline_note", ""),
        "eligibility": eligibility,
        "documents": documents,
        "attachments": [a.get("name", "") for a in notice.get("attachments", [])],
        "exclusion_words": exclusion_hits(text),
        "expect": {
            # A missing deadline must come out missing, not guessed.
            "deadline_present": bool(period_end),
            # A notice that lists no 제출서류 must be reported as "페이지에 없음".
            "documents_present": bool(documents),
            "eligibility_present": bool(eligibility),
            "attachments_present": bool(notice.get("attachments")),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=30)
    parser.add_argument("--out", default=None)
    parser.add_argument("--pause", type=float, default=1.0)
    args = parser.parse_args()

    out_dir = Path(args.out) if args.out else ROOT / "dataset" / "bizinfo" / date.today().isoformat()
    notices_dir = out_dir / "notices"
    notices_dir.mkdir(parents=True, exist_ok=True)

    opener = open_site()
    board: list[dict] = []
    page = 1
    while len(board) < args.limit:
        page_html = get(opener, LIST_URL.format(page=page))
        rows = parse_list(page_html)
        if not rows:
            break
        board.extend(rows)
        page += 1
        time.sleep(args.pause)
    board = board[: args.limit]

    with (out_dir / "list.jsonl").open("w", encoding="utf-8") as handle:
        for item in board:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")

    cases = []
    failures = []
    for index, item in enumerate(board, start=1):
        raw_path = notices_dir / f"{item['pblancId']}.html"
        if raw_path.exists() and raw_path.stat().st_size > 2000:
            page_html = raw_path.read_text(encoding="utf-8", errors="replace")
        else:
            page_html = get(opener, item["url"])
            raw_path.write_text(page_html, encoding="utf-8")
            time.sleep(args.pause)
        try:
            parsed = parse_bizinfo(page_html, item["url"]).to_dict()
        except BizinfoParseError as error:
            failures.append({"id": item["pblancId"], "error": str(error), "title": item["title"]})
            print(f"[{index}/{len(board)}] {item['pblancId']} PARSE FAIL {error}", flush=True)
            continue
        record = {"board": item, "notice": parsed}
        (notices_dir / f"{item['pblancId']}.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        cases.append(build_case(item, parsed))
        print(
            f"[{index}/{len(board)}] {item['pblancId']} "
            f"deadline={parsed.get('period_end') or '-'} "
            f"docs={len(parsed.get('documents') or [])} "
            f"elig={len(parsed.get('eligibility') or [])}",
            flush=True,
        )

    with (out_dir / "testset.jsonl").open("w", encoding="utf-8") as handle:
        for case in cases:
            handle.write(json.dumps(case, ensure_ascii=False) + "\n")

    summary = {
        "collected_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "requested": args.limit,
        "board_rows": len(board),
        "parsed": len(cases),
        "parse_failed": failures,
        "with_deadline": sum(1 for c in cases if c["expect"]["deadline_present"]),
        "without_documents": sum(1 for c in cases if not c["expect"]["documents_present"]),
        "without_attachments": sum(1 for c in cases if not c["expect"]["attachments_present"]),
        "with_exclusion_words": sum(1 for c in cases if c["exclusion_words"]),
    }
    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8"
    )

    lines = [
        "# 기업마당 실측 코퍼스",
        "",
        f"수집: {summary['collected_at']} · 게시판 {summary['board_rows']}건 중 {summary['parsed']}건 파싱",
        "",
        "| # | 공고번호 | 등록일 | 신청기간 | 마감 | 서류 | 자격문구 | 제외어 | 제목 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for index, case in enumerate(cases, start=1):
        lines.append(
            "| {n} | {id} | {posted} | {period} | {deadline} | {docs} | {elig} | {exc} | {title} |".format(
                n=index,
                id=case["id"],
                posted=case["posted"],
                period=case["period_text"],
                deadline=case["deadline"] or "없음",
                docs="있음" if case["expect"]["documents_present"] else "페이지에 없음",
                elig="있음" if case["expect"]["eligibility_present"] else "없음",
                exc=", ".join(case["exclusion_words"]) or "-",
                title=case["title"].replace("|", "/"),
            )
        )
    (out_dir / "corpus.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
