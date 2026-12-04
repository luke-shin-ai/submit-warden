"""Live re-read of the original page.

The agent does not trust its own saved snapshot at judgement time. Before it
proposes anything, it can re-fetch the source URL and compare. When the page
behind a login, or shaped without the snapshot markers, the honest answer is
"cannot compare", and the agent says that instead of pretending.

The network call is the only outbound path in the project, it is read only,
and it is started by the user with `--live`.
"""

from __future__ import annotations

import hashlib
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

from .snapshot import parse_snapshot_text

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
        result["note"] = "원문에 스냅샷 표식이 없어 필드 비교는 하지 못했습니다. 원문 HTML만 저장했습니다."
        return result

    saved_notice = parse_snapshot_text(Path(snapshot_path).read_text(encoding="utf-8"), contest_id=contest_id)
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
