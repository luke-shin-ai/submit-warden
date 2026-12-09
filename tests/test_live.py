"""The live page adapter, the reader model's reading, and their cross check.

These tests never touch the network and never need an API key. The real pages
are kept as trimmed excerpts under `fixtures/live/`: the page's own markup
(title, top_info, view_cont, attachment link) with the site's header and
footer removed. The shapes are what the parser has to survive.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from submit_warden.bizinfo import (
    BizinfoParseError,
    compare_with_snapshot,
    is_bizinfo_url,
    parse_bizinfo,
    parse_bizinfo_file,
)
from submit_warden.extract import crosscheck_deadline, extract_from_text
from submit_warden.reader import _first_json_object, compare_readings, validate_reading
from submit_warden.runner import run_fixture
from submit_warden.snapshot import parse_snapshot_file

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"
LIVE = FIXTURES / "live"

PBLN_127642 = "https://www.bizinfo.go.kr/sii/siia/selectSIIA200Detail.do?pblancId=PBLN_000000000127642"


def test_real_page_excerpt_is_read_field_by_field():
    notice = parse_bizinfo_file(LIVE / "bizinfo-PBLN_000000000127642.excerpt.html", url=PBLN_127642)
    assert notice.title.startswith("[전북] 2026년 지역기업 성장사다리 지원사업")
    assert notice.posted_at == "2026.11.03"
    assert notice.publisher == "중소벤처기업부"
    assert notice.agency == "전북테크노파크"
    assert notice.period_text == "2026.11.02 ~ 2026.11.20"
    assert notice.period_start == "2026-11-02"
    assert notice.deadline == "2026-11-20T23:59:59+09:00"
    assert len(notice.eligibility) == 1
    assert "전북 도내" in notice.eligibility[0]
    assert notice.support and "수출물류비" in notice.support[0]


def test_attachment_name_and_url_come_from_the_page_script():
    notice = parse_bizinfo_file(LIVE / "bizinfo-PBLN_000000000127642.excerpt.html")
    assert len(notice.attachments) == 1
    attachment = notice.attachments[0]
    assert attachment.name.endswith(".pdf")
    assert attachment.path == "/webapp/upload/bizinfo/file/2026/11/202611121125050554.pdf"
    assert attachment.url.startswith("https://www.bizinfo.go.kr/webapp/upload/bizinfo/file/2026/11/")


def test_a_second_page_shape_parses_with_the_same_reader():
    notice = parse_bizinfo_file(LIVE / "bizinfo-PBLN_000000000128265.excerpt.html")
    assert notice.title == "2026년 시리즈ㆍ영상 촬영 제작 지원사업 연장 공고"
    assert notice.deadline == "2026-12-11T23:59:59+09:00"
    assert notice.publisher
    assert len(notice.attachments) == 1
    assert notice.attachments[0].name.endswith(".pdf")


def test_period_without_a_date_does_not_become_a_deadline():
    html = """
    <html><body>
      <h2 class="title">상시 모집 공고</h2>
      <div class="view_cont"><ul>
        <li><span class="s_title">신청기간</span><div class="txt">상시 모집 (예산 소진 시까지)</div></li>
        <li><span class="s_title">사업개요</span><div class="txt"><p>예산 소진 시까지 접수합니다.</p></div></li>
      </ul></div>
    </body></html>
    """
    notice = parse_bizinfo(html, url="https://www.bizinfo.go.kr/x")
    assert notice.deadline == ""
    with pytest.raises(BizinfoParseError):
        notice.to_notice("langchain-2026")


def test_a_page_that_is_not_a_notice_is_refused():
    with pytest.raises(BizinfoParseError):
        parse_bizinfo("<html><body><p>로그인이 필요합니다.</p></body></html>")


def test_snapshot_comparison_reads_the_live_page_and_the_saved_summary():
    live = parse_bizinfo_file(LIVE / "bizinfo-PBLN_000000000127642.excerpt.html", url=PBLN_127642)
    saved = parse_snapshot_file(FIXTURES / "10_public_grant_correction" / "notice_01.html",
                                contest_id="langchain-2026")
    comparison = compare_with_snapshot(live, saved)
    assert comparison["fields"]["deadline_date"]["verdict"] == "same"
    assert comparison["fields"]["deadline_date"]["live"] == "2026-11-20"
    assert comparison["fields"]["eligibility"]["verdict"] == "same"
    assert comparison["fields"]["title"]["verdict"] == "similar"
    assert comparison["same"] is True


def test_recheck_live_uses_the_bizinfo_adapter(monkeypatch, tmp_path):
    from submit_warden import live as live_module

    html = (LIVE / "bizinfo-PBLN_000000000127642.excerpt.html").read_text(encoding="utf-8")
    monkeypatch.setattr(live_module, "fetch", lambda url, timeout=20.0: (html, "deadbeef" * 8))
    result = live_module.recheck_live(
        PBLN_127642,
        FIXTURES / "10_public_grant_correction" / "notice_01.html",
        "langchain-2026",
        tmp_path,
    )
    assert result["reachable"] is True
    assert result["adapter"] == "bizinfo"
    assert result["same"] is True
    assert result["live_fields"]["deadline"] == "2026-11-20T23:59:59+09:00"
    assert (tmp_path / "live-notice.json").exists()


def test_a_range_start_is_not_read_as_the_deadline():
    body = "☞ 2026.1.1.~ 공고마감일까지 수출신고 완료 건에 대해 수출물류비를 지원합니다."
    assert extract_from_text(body, 2026) == []
    body = "제출 마감: 2026년 12월 19일 20:00. 접수 시스템 점검으로 하루 앞당겨졌습니다."
    assert extract_from_text(body, 2026) == ["2026-12-19"]
    reading = crosscheck_deadline("2026-11-20T23:59:59+09:00", "☞ 2026.1.1.~ 공고마감일까지 지원", 2026, "2026-11-20")
    assert reading["conflict"] is False


def test_reader_json_survives_a_code_fence_and_string_lists():
    raw = _first_json_object(
        "```json\n{\"title\": \"공고\", \"deadline\": \"2026-11-20\", \"eligibility\": \"전북 소재 중소기업\"}\n```"
    )
    reading = validate_reading(raw, 2026)
    assert reading["deadline"] == "2026-11-20"
    assert reading["eligibility"] == ["전북 소재 중소기업"]


def test_reader_date_that_is_not_a_date_is_dropped_not_repaired():
    reading = validate_reading({"deadline": "마감일 미정", "title": "공고"}, 2026)
    assert reading["deadline"] is None
    reading = validate_reading({"deadline": "2026년 11월 40일", "title": "공고"}, 2026)
    assert reading["deadline"] is None
    reading = validate_reading({"deadline": "2026년 11월 20일", "title": "공고"}, 2026)
    assert reading["deadline"] == "2026-11-20"


def test_crosscheck_names_which_reading_disagrees():
    reading = {"deadline": "2026-12-19", "title": "공고", "eligibility": ["가"]}
    result = compare_readings(reading, "2026-12-21T20:00:00+09:00", "공고", ["가"],
                              snapshot_deadline="2026-12-21T20:00:00+09:00", snapshot_eligibility=["가"])
    assert result["deadline"]["agreement"] == "disagree"
    assert result["conflict"] is True
    assert result["deadline"]["reader"] == "2026-12-19"
    assert result["deadline"]["parser"] == "2026-12-21"


def test_reader_disagreement_holds_the_item(tmp_path):
    fixture = FIXTURES / "01_deadline_moved"
    result = run_fixture(fixture, tmp_path, reader=lambda notice, step: {"deadline": "2026-12-18"})
    assert result.state == "HELD"
    trace = (tmp_path / "trace.jsonl").read_text(encoding="utf-8")
    events = [json.loads(line)["event"] for line in trace.splitlines()]
    assert "reader_extraction" in events


def test_reader_agreement_lets_the_run_proceed(tmp_path):
    fixture = FIXTURES / "01_deadline_moved"
    result = run_fixture(fixture, tmp_path, reader=lambda notice, step: {"deadline": "2026-12-19"})
    assert result.state == "EXECUTED"
    assert result.artifacts


def test_is_bizinfo_url_is_narrow():
    assert is_bizinfo_url(PBLN_127642)
    assert not is_bizinfo_url("https://aifactory.space/ko/competitions/9326")


def test_content_excerpt_drops_the_site_chrome_and_still_parses():
    from submit_warden.bizinfo import content_excerpt

    body = (LIVE / "bizinfo-PBLN_000000000127642.excerpt.html").read_text(encoding="utf-8")
    block = body[body.find('<div class="sub_cont support_project">'):]
    full = "<html><head><style>.btn_share{color:red}</style></head><body><div class=\"gnb\">메뉴</div>" + block + "</body></html>"
    excerpt = content_excerpt(full)
    assert "btn_share" not in excerpt
    assert 'class="gnb"' not in excerpt
    notice = parse_bizinfo(excerpt)
    assert notice.title.startswith("[전북]")
    assert notice.deadline == "2026-11-20T23:59:59+09:00"


def test_download_button_gives_the_endpoint_that_serves_the_file():
    """`fileLoad()` arguments 404 on the live site; the download button works.

    The excerpt below keeps both links in the shape the page uses: the fileLoad
    call inside the attachment list and the `/cmm/fms/fileDown.do` anchor whose
    title names the file.
    """
    html = """
    <html><body>
      <h2 class="title">다운로드 링크 모양 확인용 공고</h2>
      <div class="view_cont"><ul>
        <li><span class="s_title">신청기간</span><div class="txt">2026.12.08 ~ 2026.12.18</div></li>
        <li><span class="s_title">사업개요</span><div class="txt"><p>확인용입니다.</p></div></li>
      </ul>
      <a href="#none" onclick="fileLoad('/webapp/upload/bizinfo/file/2026/12/' + '/' + '202612081324500449.hwpx', '공고문.hwpx')">공고문.hwpx</a>
      <a href="/cmm/fms/fileDown.do?atchFileId=FILE_000000000781876&amp;fileSn=0&amp;downloadToken=abc"
         target="_blank" title="첨부파일 공고문.hwpx 다운로드">다운로드</a>
      </div>
    </body></html>
    """
    notice = parse_bizinfo(html, url="https://www.bizinfo.go.kr/x")
    assert len(notice.attachments) == 1
    attachment = notice.attachments[0]
    assert attachment.url.endswith("202612081324500449.hwpx")
    assert attachment.download_url.startswith("https://www.bizinfo.go.kr/cmm/fms/fileDown.do?atchFileId=FILE_")
    assert "downloadToken=abc" in attachment.download_url
