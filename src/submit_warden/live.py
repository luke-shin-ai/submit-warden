"""Live re-read of the original page.

The agent does not trust its own saved snapshot at judgement time. Before it
proposes anything, it can re-fetch the source URL and compare. When the page
behind a login, or shaped without the snapshot markers, the honest answer is
"cannot compare", and the agent says that instead of pretending.

A real 기업마당 page has no snapshot markers, so a second reader understands
that site's own markup (`bizinfo.py`) and compares the fields it can compare.
The saved snapshot in this repository is a summary of the page, not a copy,
which is why the comparison asks "does the page still say the same date and
the same eligibility lines", never "are the bytes equal".

The network call is the only outbound path in the project, it is read only,
and it is started by the user with `--live`.
"""

from __future__ import annotations

import hashlib
import json
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

from .bizinfo import BizinfoParseError, compare_with_snapshot, is_bizinfo_url, parse_bizinfo
from .snapshot import parse_snapshot_file, parse_snapshot_text

USER_AGENT = "SubmitWarden/0.1 (reproduction check; contact: repository owner)"


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        if data.strip():
            self.parts.append(data.strip())

    def text(self) -> str:
        return " ".join(" ".join(self.parts).split())


def visible_text(html: str) -> str:
    parser = _Text()
    parser.feed(html)
    return parser.text()


def fetch(url: str, timeout: float = 20.0) -> tuple[str, str]:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 (fixed scheme check below)
        charset = response.headers.get_content_charset() or "utf-8"
        html = response.read().decode(charset, errors="replace")
    return html, hashlib.sha256(visible_text(html).encode("utf-8")).hexdigest()


def recheck_live(source_url: str, snapshot_path: str | Path, contest_id: str, raw_dir: str | Path) -> dict:
    if not source_url.startswith(("http://", "https://")):
        return {"reachable": False, "same": None, "note": "원문 주소가 없습니다."}
    try:
        html, live_sha = fetch(source_url)
    except Exception as error:  # network, TLS, timeout, 403
        return {"reachable": False, "same": None, "note": "원문을 다시 읽지 못했습니다: %s" % error}

    raw_target = Path(raw_dir)
    raw_target.mkdir(parents=True, exist_ok=True)
    raw_path = raw_target / ("live-%s.html" % live_sha[:12])
    raw_path.write_text(html, encoding="utf-8")

    result: dict = {
        "reachable": True,
        "url": source_url,
        "raw_path": str(raw_path),
        "live_text_sha256": live_sha,
        "same": None,
    }
    try:
        live_notice = parse_snapshot_text(html, contest_id=contest_id)
    except Exception:
        live_notice = None

    saved_notice = parse_snapshot_text(Path(snapshot_path).read_text(encoding="utf-8"), contest_id=contest_id)

    if live_notice is not None:
        result["adapter"] = "snapshot-markers"
        result["same"] = live_notice.canonical() == saved_notice.canonical()
        result["note"] = (
            "원문이 저장본과 같습니다." if result["same"]
            else "원문이 저장본과 다릅니다. 스냅샷을 다시 뜨고 판단을 다시 해야 합니다."
        )
        result["live_fields"] = {
            "deadline": live_notice.deadline,
            "required_fields": live_notice.required_fields,
            "eligibility_count": len(live_notice.eligibility),
        }
        return result

    if is_bizinfo_url(source_url):
        try:
            parsed = parse_bizinfo(html, url=source_url)
        except BizinfoParseError as error:
            result["adapter"] = "bizinfo"
            result["note"] = "기업마당 페이지의 구조를 읽지 못했습니다: %s" % error
            return result
        result["adapter"] = "bizinfo"
        result["live_fields"] = parsed.to_dict()
        result["comparison"] = compare_with_snapshot(parsed, saved_notice)
        result["same"] = result["comparison"]["same"]
        if result["same"] is True:
            result["note"] = "기업마당 원문에서 다시 읽은 마감과 자격이 저장본과 맞습니다."
        elif result["same"] is False:
            result["note"] = "기업마당 원문이 저장본과 다릅니다. 스냅샷 없이 판단하지 않습니다."
        else:
            result["note"] = "필드를 나란히 놓을 수 없어 같다/다르다를 말하지 않습니다."
        notice_path = raw_target / "live-notice.json"
        try:
            notice_path.write_text(json.dumps(parsed.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
            result["notice_path"] = str(notice_path)
        except OSError:
            pass
        return result

    result["adapter"] = "none"
    result["note"] = "원문에 스냅샷 표식이 없어 필드 비교는 하지 못했습니다. 원문 HTML만 저장했습니다."
    return result
