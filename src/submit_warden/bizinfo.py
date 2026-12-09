"""Reading a real 기업마당 (bizinfo.go.kr) notice page.

The saved snapshots use `data-sw-*` markers because the capture step owns the
markup. A real page has no such markers, so `--live` needs a second reader that
understands the site's own structure:

    h2.title                         제목
    div.top_info li                  게시일
    div.view_cont ul > li            span.s_title + div.txt  (신청기간, 사업개요 ...)
    a[onclick*="fileLoad"]           첨부 파일 (경로와 파일 이름이 인자로 들어 있다)

Everything here is plain Python over the HTML parser already used for
snapshots. No network call, no model, no third party HTML library. When a
field is not on the page the value stays empty and the caller has to say so;
nothing is guessed into a deadline.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urljoin

from .models import KST, Notice, now_default, to_iso
from .snapshot import find_nodes, iter_nodes, node_text, parse_html_tree

BIZINFO_HOSTS = ("bizinfo.go.kr",)
BIZINFO_ORIGIN = "https://www.bizinfo.go.kr"
DATE_IN_PERIOD = re.compile(r"(20\d{2})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})")
ARROW = "\u261e"  # ☞
NO_DEADLINE_WORDS = ("상시", "예산 소진", "예산소진", "별도 안내", "추후")


class BizinfoParseError(ValueError):
    """The page does not look like a 기업마당 지원사업 detail page."""


@dataclass
class Attachment:
    name: str
    path: str
    url: str
    # The link the download button actually uses. `path` comes from the
    # fileLoad() argument and answers 404 on the live site; fileDown.do is the
    # endpoint that serves the bytes, and its title attribute carries the name.
    download_url: str = ""

    def to_dict(self) -> dict:
        data = {"name": self.name, "path": self.path, "url": self.url}
        if self.download_url:
            data["download_url"] = self.download_url
        return data


@dataclass
class BizinfoNotice:
    """What one real page says, before any judgement is made."""

    url: str
    title: str = ""
    category: str = ""
    posted_at: str = ""
    publisher: str = ""
    agency: str = ""
    period_text: str = ""
    period_start: str = ""
    period_end: str = ""
    deadline: str = ""
    deadline_note: str = ""
    summary: str = ""
    guidance: list[str] = field(default_factory=list)
    support: list[str] = field(default_factory=list)
    apply_method: str = ""
    apply_site: str = ""
    inquiry: str = ""
    eligibility: list[str] = field(default_factory=list)
    documents: list[str] = field(default_factory=list)
    attachments: list[Attachment] = field(default_factory=list)
    fields: dict[str, str] = field(default_factory=dict)

    @property
    def body(self) -> str:
        lines = [line.strip() for line in self.summary.splitlines() if line.strip()]
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return {
            "url": self.url,
            "title": self.title,
            "category": self.category,
            "posted_at": self.posted_at,
            "publisher": self.publisher,
            "agency": self.agency,
            "period_text": self.period_text,
            "period_start": self.period_start,
            "period_end": self.period_end,
            "deadline": self.deadline,
            "deadline_note": self.deadline_note,
            "summary": self.summary,
            "guidance": self.guidance,
            "support": self.support,
            "apply_method": self.apply_method,
            "apply_site": self.apply_site,
            "inquiry": self.inquiry,
            "eligibility": self.eligibility,
            "documents": self.documents,
            "attachments": [item.to_dict() for item in self.attachments],
            "fields": self.fields,
        }

    def plain_text(self) -> str:
        """The page as a person reads it, for the reader model.

        The 신청기간 line is the page's own text. The parsed deadline is left
        out on purpose, so the reading is independent of the parser.
        """
        lines = [
            "제목: %s" % self.title,
            "게시일: %s" % self.posted_at,
            "소관부처: %s" % self.publisher,
            "사업수행기관: %s" % self.agency,
            "신청기간: %s" % self.period_text,
        ]
        if self.summary:
            lines.append("사업개요:")
            lines.extend("  " + line for line in self.body.splitlines())
        if self.apply_method:
            lines.append("사업신청 방법: %s" % self.apply_method)
        if self.inquiry:
            lines.append("문의처: %s" % self.inquiry)
        if self.attachments:
            lines.append("첨부파일:")
            lines.extend("  %s" % item.name for item in self.attachments)
        return "\n".join(lines)

    def to_notice(self, contest_id: str, retrieved_at: str | None = None,
                  source_id: str = "live") -> Notice:
        """Turn the page into the same Notice type the snapshots use.

        Refuses when the page does not carry a readable end date. A made up
        deadline would poison every comparison that follows.
        """
        if not self.deadline:
            raise BizinfoParseError("원문에서 마감일을 확정하지 못했습니다: %s" % (self.period_text or "신청기간 없음"))
        return Notice(
            contest_id=contest_id,
            title=self.title,
            deadline=self.deadline,
            eligibility=list(self.eligibility),
            required_fields=list(self.documents),
            body=self.body,
            source_url=self.url,
            retrieved_at=retrieved_at or to_iso(now_default()),
            source_id=source_id,
        )


def is_bizinfo_url(url: str) -> bool:
    return any(host in url for host in BIZINFO_HOSTS)


def _label_key(text: str) -> str:
    return re.sub(r"[\s:：]+", "", text)


def _split_lines(text: str) -> list[str]:
    cleaned = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines()]
    return [line for line in cleaned if line]


def _dates(text: str) -> list[str]:
    found = []
    for match in DATE_IN_PERIOD.finditer(text or ""):
        year, month, day = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
        try:
            found.append(datetime(year, month, day, tzinfo=KST).date().isoformat())
        except ValueError:
            continue
    return found


def _arrow_items(summary: str) -> list[str]:
    """Every ☞ line in 사업개요, deduped in page order.

    기업마당 pages use the same arrow for 대상 and for 지원내용. Both are kept
    as written; the split below only decides which list a line lands in.
    """
    items: list[str] = []
    for line in (summary or "").splitlines():
        for match in re.finditer(r"%s\s*(.+)" % ARROW, line):
            quote = re.sub(r"\s+", " ", match.group(1)).strip()
            quote = quote.split(ARROW)[0].strip()
            if quote and quote not in items:
                items.append(quote)
    return items


def _is_support_line(item: str) -> bool:
    return "지원" in item and "대상" not in item and "자격" not in item


def _attachment(event: str) -> Attachment | None:
    literals = re.findall(r"'([^']*)'", event or "")
    if not literals:
        literals = re.findall(r'"([^"]*)"', event or "")
    if not literals:
        return None
    if len(literals) >= 2:
        path = "".join(literals[:-1])
        name = literals[-1].strip()
    else:
        path = literals[0]
        name = path.rstrip("/").split("/")[-1]
    path = re.sub(r"/{2,}", "/", path)
    if not path:
        return None
    return Attachment(name=name or path.rsplit("/", 1)[-1], path=path,
                      url=urljoin(BIZINFO_ORIGIN, path))


def parse_bizinfo(html: str, url: str = "") -> BizinfoNotice:
    root = parse_html_tree(html)
    view = next(find_nodes(root, tag="div", class_name="view_cont"), None)
    title_node = next(find_nodes(root, tag="h2", class_name="title"), None)
    if view is None and title_node is None:
        raise BizinfoParseError("기업마당 상세 페이지의 본문 구역을 찾지 못했습니다.")

    notice = BizinfoNotice(url=url)
    if title_node is not None:
        notice.title = node_text(title_node)
    category = next(find_nodes(root, tag="div", class_name="category"), None)
    if category is not None:
        notice.category = node_text(category)
    top_info = next(find_nodes(root, tag="div", class_name="top_info"), None)
    if top_info is not None:
        first_li = next(find_nodes(top_info, tag="li"), None)
        if first_li is not None:
            notice.posted_at = node_text(first_li)

    if view is not None:
        for li in find_nodes(view, tag="li"):
            label_node = next(find_nodes(li, tag="span", class_name="s_title"), None)
            value_node = next(find_nodes(li, tag="div", class_name="txt"), None)
            if label_node is None or value_node is None:
                continue
            label = _label_key(node_text(label_node))
            value = node_text(value_node, keep_breaks=True)
            if not label:
                continue
            notice.fields[label] = value
            if label == "소관부처·지자체":
                notice.publisher = node_text(value_node)
            elif label == "사업수행기관":
                notice.agency = node_text(value_node)
            elif label == "신청기간":
                notice.period_text = " ".join(node_text(value_node).split())
            elif label == "사업개요":
                notice.summary = value
            elif label == "사업신청방법":
                notice.apply_method = node_text(value_node)
            elif label == "사업신청사이트":
                notice.apply_site = node_text(value_node)
            elif label == "문의처":
                notice.inquiry = node_text(value_node)
            elif label in ("제출서류", "제출서류목록"):
                notice.documents = _split_lines(value)

        for anchor in find_nodes(view, tag="a"):
            onclick = anchor.attrs.get("onclick") or ""
            if "fileLoad" not in onclick:
                continue
            attachment = _attachment(onclick)
            if attachment and all(item.url != attachment.url for item in notice.attachments):
                notice.attachments.append(attachment)

        # The download buttons sit outside `view_cont`, so this scan covers the
        # whole document rather than the body block.
        downloads = {}
        for anchor in find_nodes(root, tag="a"):
            href = anchor.attrs.get("href") or ""
            if "fileDown.do" not in href:
                continue
            title = anchor.attrs.get("title") or ""
            name = title.replace("첨부파일", "", 1).replace("다운로드", "").strip()
            if name:
                downloads[name] = urljoin(BIZINFO_ORIGIN, href)
        for attachment in notice.attachments:
            if not attachment.download_url:
                attachment.download_url = downloads.get(attachment.name, "")

    dates = _dates(notice.period_text)
    if dates:
        notice.period_start = dates[0]
        notice.period_end = dates[-1]
        notice.deadline = "%sT23:59:59+09:00" % notice.period_end
        notice.deadline_note = "공고문에 시각 표기가 없어 마감일 23:59:59로 두었습니다."
    else:
        notice.deadline_note = "신청기간에 날짜가 없습니다: %s" % (notice.period_text or "비어 있음")
        if any(word in (notice.period_text or "") for word in NO_DEADLINE_WORDS):
            notice.deadline_note = "신청기간이 날짜로 닫히지 않습니다: %s" % notice.period_text

    notice.guidance = _arrow_items(notice.summary)
    notice.support = [item for item in notice.guidance if _is_support_line(item)]
    notice.eligibility = [item for item in notice.guidance if not _is_support_line(item)]
    target = notice.fields.get("지원대상") or notice.fields.get("신청자격")
    if target:
        for line in _split_lines(target):
            if line not in notice.eligibility:
                notice.eligibility.append(line)
    return notice


def parse_bizinfo_file(path: str, url: str = "") -> BizinfoNotice:
    with open(path, encoding="utf-8", errors="replace") as handle:
        return parse_bizinfo(handle.read(), url=url)


EXCERPT_HEADER = """<!-- 기업마당 상세 페이지의 본문 구역만 옮긴 발췌본입니다.
     머리말, 메뉴, 꼬리말, 스타일은 걷어냈습니다. 전체 페이지의 텍스트 해시는
     실행 기록의 fetch.json 에 있습니다. 파서 시험과 근거 보관용입니다. -->
<html lang="ko"><head><meta charset="utf-8"></head><body>
"""


def content_excerpt(html: str) -> str:
    """The notice part of a 기업마당 page, kept as evidence.

    The full page is about 100KB of site chrome. What matters for a record is
    the block the parser read, and keeping the whole page would drag the
    site's own script and style into this repository.
    """
    start = html.find('<div class="sub_cont support_project">')
    if start < 0:
        start = html.find('<div class="view_cont"')
    if start < 0:
        return html
    end = html.find('<div class="tag_list">', start)
    block = html[start:end] if end > start else html[start:]
    return EXCERPT_HEADER + block + "\n</body></html>\n"


# ----------------------------------------------------------------------
# Comparing the live page with the saved snapshot.
#
# The saved snapshot in this repository is a hand-written summary of the page,
# not a copy of it, so a byte comparison is the wrong test. Compare what both
# claim: the deadline date, and whether each saved eligibility line is still
# visible in the live text. Say "not comparable" rather than "same" when one
# side is empty.

TOKEN = re.compile(r"[0-9A-Za-z가-힣]{2,}")


def _tokens(text: str) -> list[str]:
    return [token.lower() for token in TOKEN.findall(text or "")]


def _coverage(saved_text: str, live_text: str) -> float:
    saved = _tokens(saved_text)
    if not saved:
        return 0.0
    live = _tokens(live_text)
    hits = 0
    for token in saved:
        if any(token in other or other in token for other in live):
            hits += 1
    return hits / len(saved)


def compare_with_snapshot(parsed: BizinfoNotice, notice: Notice) -> dict:
    import difflib

    fields: dict[str, dict] = {}

    ratio = difflib.SequenceMatcher(
        None, re.sub(r"\s+", "", parsed.title), re.sub(r"\s+", "", notice.title)
    ).ratio()
    if not parsed.title or not notice.title:
        title_verdict = "not_comparable"
    elif ratio >= 0.98:
        title_verdict = "same"
    elif ratio >= 0.7:
        title_verdict = "similar"
    else:
        title_verdict = "differs"
    fields["title"] = {"saved": notice.title, "live": parsed.title,
                       "similarity": round(ratio, 3), "verdict": title_verdict}

    saved_date = (notice.deadline or "")[:10]
    live_date = (parsed.deadline or "")[:10]
    if not saved_date or not live_date:
        deadline_verdict = "not_comparable"
    else:
        deadline_verdict = "same" if saved_date == live_date else "differs"
    fields["deadline_date"] = {"saved": saved_date or None, "live": live_date or None,
                               "verdict": deadline_verdict}

    live_eligibility = "\n".join(parsed.eligibility)
    matched, unmatched = [], []
    for item in notice.eligibility:
        ratio_item = _coverage(item, live_eligibility)
        record = {"saved": item, "coverage": round(ratio_item, 3)}
        (matched if ratio_item >= 0.6 else unmatched).append(record)
    if not notice.eligibility or not parsed.eligibility:
        eligibility_verdict = "not_comparable"
    elif not unmatched:
        eligibility_verdict = "same"
    elif matched:
        eligibility_verdict = "partial"
    else:
        eligibility_verdict = "differs"
    fields["eligibility"] = {"matched": matched, "unmatched": unmatched,
                             "live_count": len(parsed.eligibility),
                             "verdict": eligibility_verdict}

    fields["attachments"] = {
        "live": [item.name for item in parsed.attachments],
        "saved_required_fields": list(notice.required_fields),
        "verdict": "not_comparable",
        "note": "제출서류 목록은 페이지 본문이 아니라 첨부 공고문 안에 있습니다. 첨부 이름만 기록했습니다.",
    }

    strict = [fields[name]["verdict"] for name in ("deadline_date", "title", "eligibility")]
    if "differs" in strict:
        same: bool | None = False
    elif all(verdict == "not_comparable" for verdict in strict):
        same = None
    else:
        same = True
    return {
        "basis": "저장본은 원문 사본이 아니라 옮겨 적은 요약입니다. 마감 날짜와 자격 문장이 지금도 보이는지를 비교했습니다.",
        "fields": fields,
        "same": same,
    }
