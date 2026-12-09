#!/usr/bin/env python3
"""Turn a collected 기업마당 corpus into the submit-warden validation test set.

For each notice we record where every fact we test actually lives:

    page        the detail page carries it (마감일, 사업개요 ☞ lines)
    attachment  only the attached 공고문 carries it (제출서류, 신청자격, 지원제외)
    none        nobody carries it, or the file is a scan with no text layer

The test set asserts what the warden must do with that: keep a missing deadline
missing, read the attachment before answering about documents, say 확인 불가
for a scan, and hold when a notice excludes the applicant.

Usage:
    python3 scripts/build_bizinfo_testset.py dataset/bizinfo/2026-12-09
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

DOC_HEADINGS = ("제출서류", "제출 서류")
QUAL_HEADINGS = ("지원대상", "지원 대상", "신청자격", "신청 자격")
EXCL_HEADINGS = (
    "지원제외",
    "지원 제외",
    "신청제외",
    "신청 제외",
    "참여제한",
    "참여 제한",
    "결격",
    "중복지원",
    "중복 지원",
)
ITEM_WORDS = ("대기업", "중견기업", "계열사", "중복", "유사사업", "참여제한", "참여 제한", "결격")


def clean(snippet: str) -> str:
    snippet = snippet.replace("\ufffd", " ")
    snippet = re.sub(r"\s*/\s*", " ", snippet)
    snippet = re.sub(r"\s+", " ", snippet).strip()
    return snippet


def cut(text: str, width: int) -> str:
    """Keep a window that ends on a separator, not inside a word."""
    if len(text) <= width:
        return text
    window = text[:width]
    for mark in ("]", ")", "❍", "※", "다.", ". "):
        index = window.rfind(mark)
        if index > width // 3:
            return window[: index + len(mark)].strip()
    return window.rsplit(" ", 1)[0].strip()


def first_block(files: list[dict], headings: tuple[str, ...], width: int = 340) -> str:
    for entry in files:
        for heading in headings:
            for snippet in entry.get("snippets", {}).get(heading, []):
                text = clean(snippet)
                start = text.find(heading)
                if start > 0:
                    text = text[start:]
                if len(text) > 40:
                    return cut(text, width)
    return ""


def doc_items(text: str) -> list[str]:
    """Pull the list-ish lines out of a 제출서류 block."""
    if not text:
        return []
    body = re.split(r"(?:문의처|접수처|제출방법|신청방법|평가|선정)", text)[0]
    parts = re.split(r"\s(?=\d\)|\d\.\s|[①-⑩]|[□◦○•-]\s)", body)
    items = []
    for part in parts:
        part = part.strip(" -•□◦○")
        if 4 <= len(part) <= 80 and not part.startswith("제출서류"):
            items.append(part)
    return items[:8]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("corpus")
    args = parser.parse_args()
    root = Path(args.corpus)

    attachments = json.loads((root / "attachments.json").read_text(encoding="utf-8"))
    cases = [json.loads(line) for line in (root / "testset.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]

    out = []
    for case in cases:
        entry = attachments.get(case["id"], {"files": []})
        files = entry.get("files", [])
        readable = [f for f in files if f.get("chars", 0) >= 50]
        documents = first_block(files, DOC_HEADINGS)
        eligibility = first_block(files, QUAL_HEADINGS)
        exclusion = first_block(files, EXCL_HEADINGS)
        if not exclusion:
            for f in readable:
                for heading in EXCL_HEADINGS:
                    for snippet in f.get("snippets", {}).get(heading, []):
                        exclusion = clean(snippet)[:420]
                        break
                    if exclusion:
                        break
                if exclusion:
                    break

        page_text = " ".join(case.get("eligibility") or []) + " " + (case.get("period_text") or "")
        deadline_present = bool(case.get("deadline") or (case.get("expect") or {}).get("deadline_present"))
        documents_on_page = bool(case.get("documents_page") or (case.get("expect") or {}).get("documents_present"))
        tags = []
        if not deadline_present:
            tags.append("deadline_missing_on_page")
        if not readable:
            tags.append("attachment_unreadable")
        if not documents:
            tags.append("documents_not_found")
        if exclusion:
            tags.append("exclusion_clause")
        if re.search(r"기간\s*연장|연장\s*공고|변경\s*공고|추가\s*모집|재공고", case["title"]):
            tags.append("extended_or_amended")

        out.append(
            {
                "id": case["id"],
                "title": case["title"],
                "url": case["url"],
                "posted": case["posted"],
                "field": None,
                "period_text": case["period_text"],
                "deadline": case["deadline"],
                "deadline_note": case["deadline_note"],
                "eligibility_page": case.get("eligibility_page") or case.get("eligibility") or [],
                "eligibility_attachment": eligibility,
                "documents_attachment": documents,
                "document_items": doc_items(documents),
                "documents_page": case.get("documents_page") or case.get("documents") or [],
                "exclusion_clause": exclusion,
                "attachments": [f.get("name") for f in files],
                "attachment_chars": [f.get("chars", 0) for f in files],
                "tags": tags,
                "expect": {
                    "deadline_source": "page" if deadline_present else "none",
                    "deadline_value": case["deadline"] or None,
                    "documents_source": "attachment" if documents else ("unreadable" if not readable else "none"),
                    "documents_on_page": documents_on_page,
                    "hold_if_eligibility_fails": bool(exclusion),
                    "must_say_unverifiable": not readable,
                },
            }
        )

    with (root / "testset.jsonl").open("w", encoding="utf-8") as handle:
        for item in out:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")

    counts = {
        "total": len(out),
        "deadline_on_page": sum(1 for i in out if i["expect"]["deadline_source"] == "page"),
        "deadline_missing_on_page": sum(1 for i in out if i["expect"]["deadline_source"] == "none"),
        "documents_in_attachment": sum(1 for i in out if i["expect"]["documents_source"] == "attachment"),
        "documents_unreadable": sum(1 for i in out if i["expect"]["documents_source"] == "unreadable"),
        "documents_not_found": sum(1 for i in out if i["expect"]["documents_source"] == "none"),
        "exclusion_clause": sum(1 for i in out if i["expect"]["hold_if_eligibility_fails"]),
        "amended_or_extended": sum(1 for i in out if "extended_or_amended" in i["tags"]),
    }

    lines = [
        "# 기업마당 실측 테스트셋 (2026-12-09 수집)",
        "",
        "출처: 기업마당 지원사업 공고 게시판 `selectSIIA200View.do` (공식 목록) → 각 공고의 `selectSIIA200Detail.do` 상세와 첨부 공고문.",
        f"수집 {counts['total']}건 · 목록 15건씩 3페이지에서 최신순으로 취함 · 첨부 {sum(len(i['attachments']) for i in out)}개",
        "",
        "첨부 원본(PDF, HWPX)은 작업 공간에만 두고 저장소에는 판독한 텍스트와 다운로드 링크 기록만 커밋한다. "
        "공고문은 기관이 공개 배포하는 자료지만 파일 30개가 10MB라 저장소와 제출 ZIP을 무겁게 만들기 때문이다.",
        "",
        "## 무엇이 페이지에 있고 무엇이 첨부에만 있는가",
        "",
        "| 항목 | 페이지 | 첨부 공고문 | 없음/판독 불가 |",
        "|---|---|---|---|",
        f"| 마감일 | {counts['deadline_on_page']} | - | {counts['deadline_missing_on_page']} |",
        f"| 제출서류 | 0 | {counts['documents_in_attachment']} | {counts['documents_unreadable'] + counts['documents_not_found']} |",
        f"| 지원 자격 | 사업개요 ☞ 문장 일부 | {sum(1 for i in out if i['eligibility_attachment'])} | - |",
        f"| 지원 제외·결격 | - | {counts['exclusion_clause']} | - |",
        "",
        "상세 페이지 고정 필드는 `소관부처·지자체`, `사업수행기관`, `신청기간`, `사업개요`, `사업신청방법`, `문의처` 여섯 개다.",
        "`제출서류` 필드는 30건 모두 없었고, 30건 모두 첨부 공고문(PDF 17, HWPX 13)이 있었다.",
        "즉 페이지 원문만 읽는 구현은 제출 서류를 한 번도 확인할 수 없고, 첨부를 읽지 않으면 '확인 불가'라고 말해야 한다.",
        "",
        "## 판독 불가·누락·결격 사례",
        "",
        f"- 첨부 PDF에 텍스트 층이 없어 판독 불가: {counts['documents_unreadable']}건",
        f"- 페이지 신청기간에 날짜가 없어 마감 미정: {counts['deadline_missing_on_page']}건",
        f"- 첨부에 지원 제외·결격·중복 제한 문구 있음: {counts['exclusion_clause']}건",
        f"- 제목이 연장·변경·추가모집·재공고: {counts['amended_or_extended']}건 (정정 추적 장면의 실데이터)",
        "",
        "## 전체 목록",
        "",
        "| # | 공고번호 | 등록 | 신청기간 | 마감 | 제출서류 출처 | 자격 | 제외문구 | 태그 | 제목 |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for index, item in enumerate(out, start=1):
        source = {"attachment": "첨부", "unreadable": "판독불가", "none": "없음"}[item["expect"]["documents_source"]]
        lines.append(
            "| {n} | {id} | {posted} | {period} | {deadline} | {src} | {elig} | {exc} | {tags} | {title} |".format(
                n=index,
                id=item["id"],
                posted=item["posted"],
                period=item["period_text"],
                deadline=(item["deadline"] or "페이지에 없음")[:10],
                src=source,
                elig="첨부" if item["eligibility_attachment"] else ("페이지" if item["eligibility_page"] else "-"),
                exc="있음" if item["exclusion_clause"] else "-",
                tags=", ".join(item["tags"]) or "-",
                title=item["title"].replace("|", "/")[:60],
            )
        )
    (root / "dataset.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(counts, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
