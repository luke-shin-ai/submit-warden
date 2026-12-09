#!/usr/bin/env python3
"""Build the 30-row notice label set for the submission warden.

Source of truth: CASES below. The script writes
  eval/labels.csv
  eval/cases/<id>/prior_state.json
  eval/cases/<id>/notice_01.json
  eval/cases/<id>/event.json

Run it from the repository root:

    python scripts/build_labels.py

The label vocabulary follows the state machine in
src/submit_warden/state_machine.py. `expected_action` is one answer per row;
`action_group` is the four-way bucket the boundary document fixes at
10 act / 12 silent / 5 hold / 3 approval.

Every case is a real contest notice, or a one-field variant of one. The
`variant_field` column names the single field that was changed for a
reconstructed case and is empty for a real one.
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
EVAL = REPO / "eval"
sys.path.insert(0, str(REPO / "src"))

from submit_warden.models import Notice  # noqa: E402

PROFILES = {
    # immediate notification, grand prize goal, not submitted yet
    "A": {"notify_window_hours": 720, "goal": "grand_prize"},
    # same goal, but only speaks inside the 48 hour window before the deadline
    "B": {"notify_window_hours": 48, "goal": "grand_prize"},
    # participation only, immediate, already submitted (last submission counts)
    "C": {"notify_window_hours": 720, "goal": "participation"},
}

CONTEST = {
    "langchain-2026": "2026 LangChain Personal Agent Hackathon",
    "k-water-2026": "제5회 대국민 K-water AI 경진대회",
    "smartcity-ai-2026": "국가시범도시 AI 공모전 Track 01 냄새의 이력서",
    "qnx-2026": "QNX Global Hackathon 2026",
    "codegeist-2026": "Codegeist 2026: Build with context. Ship with confidence.",
    "relate-2026": "Relate by Neo4j Hackathon",
    "kiroween-2026": "Kiroween 2026",
}

D = {
    "langchain-2026": "2026-12-21T20:00:00+09:00",
    "k-water-2026": "2026-12-13T10:00:00+09:00",
    "smartcity-ai-2026": "2026-12-14T18:00:00+09:00",
    "qnx-2026": "2026-12-16T04:00:00+09:00",
    "codegeist-2026": "2026-12-23T05:00:00+09:00",
    "relate-2026": "2026-12-12T11:00:00+09:00",
    "kiroween-2026": "2026-12-05T07:00:00+09:00",
}

LANGCHAIN_FIELDS = [
    "10쪽 설명서",
    "3분 이내 영상",
    "고정 커밋 또는 ZIP, README, 예제 데이터",
]
KWATER_FIELDS = ["submission.jsonl", "evidence", "prevention", "references", "risk_level"]
SMARTCITY_FIELDS = ["제안서 본문", "첨부 10개 이내 (ZIP, JPG, PNG, MP4, PDF)"]
QNX_FIELDS = ["공개 저장소, LICENSE", "카테고리 1개", "빌드와 실행 안내", "설명문", "YouTube 영상 3분 이내"]
CG_FIELDS = ["Forge 앱", "설치 링크와 설치 지침", "설명문", "영상 5분 미만"]
RELATE_FIELDS = ["공개 저장소, topic relate", "설치 안내", "2분 이내 영상 또는 동작 데모 링크", "AI 도구 고지"]
KI_FIELDS = ["공개 GitHub 저장소, LICENSE", ".kiro 폴더", "동작 앱 URL", "YouTube 영상 3분 이내", "Kiro 활용 write-up"]

# What the page itself says. `evidence_excerpt` stays the quoted ground for
# the label; the body is the notice as a reader would meet it. Reconstructed
# cases get a body that states only the reconstructed fact, so the harness
# does not read the original value in the same page and call it a conflict.
BODIES = {
    "LC-02": ("2026 LangChain Personal Agent Hackathon 제출 마감을 2026-12-18 20:00으로 앞당깁니다. 다른 요건과 심사 기준은 그대로입니다.",
              "2026 LangChain Personal Agent Hackathon 제출 마감은 2026-12-21 20:00입니다."),
    "LC-03": ("2026 LangChain Personal Agent Hackathon 공고. 제출 마감은 2026-12-21 20:00이고 필수 제출물은 10쪽 설명서, 3분 이내 영상, 고정 커밋 또는 ZIP입니다.",
              "2026 LangChain Personal Agent Hackathon 공고. 제출 마감은 2026-12-21 20:00이고 필수 제출물은 10쪽 설명서, 3분 이내 영상, 고정 커밋 또는 ZIP입니다."),
    "LC-04": ("온라인 사전설명회 녹화본을 공개했습니다. 제출 요건과 마감, 심사 기준은 바뀌지 않았습니다.",
              "사전설명회 일정과 접속 링크를 안내합니다. 제출 마감은 2026-12-21 20:00입니다."),
    "LC-05": ("2026 LangChain Personal Agent Hackathon 제출 마감을 2026-12-24 20:00으로 연장합니다. 다른 요건은 그대로입니다.",
              "2026 LangChain Personal Agent Hackathon 제출 마감은 2026-12-21 20:00입니다."),
    "LC-06": ("제출물 2.4: 2분 이내 영상. 사용자와 문제, 정상 작동, 정정 장면, 결과를 담습니다.",
              "제출물 2.4: 3분 이내 영상. 사용자와 문제, 정상 작동, 정정 장면, 결과를 담습니다."),
    "KW-05": ("학습 사진의 sample_id 앞부분은 같은 사고 사례를 뜻하지 않습니다.",
              "학습 사진의 sample_id에서 앞에 붙는 부분은 동일한 사고 사례를 나타내는 표기가 아닙니다."),
    "KW-07": ("6회차 재제출 안내. 마감은 2026-12-13 10:00이고 마감 시점에 최고 점수가 자동 지정됩니다.",
              "6회차 재제출 안내. 마감은 2026-12-13 10:00이고 마감 시점에 최고 점수가 자동 지정됩니다."),
    "SC-02": ("4-4 필요기술: 발생 경로 예측, 대기오염물질 분석, 확산 예측, 영향 평가.",
              "4-4 필요기술: 발생 경로 예측, 대기오염물질 분석과 확산 예측, 영향 평가."),
    "SC-03": ("국가시범도시 AI 공모전 접수 마감 안내. 접수 마감은 2026-12-14 18:00입니다.",
              "국가시범도시 AI 공모전 접수 마감 안내. 접수 마감은 2026-12-14 18:00입니다."),
    "SC-04": ("수정본 업로드 안내. 접수 마감은 2026-12-14 18:00이고 그 전까지 접수확인 및 수정에서 다시 올릴 수 있습니다.",
              "수정본 업로드 안내. 접수 마감은 2026-12-14 18:00이고 그 전까지 접수확인 및 수정에서 다시 올릴 수 있습니다."),
    "KI-01": ("제출이 마감되었습니다. 제출 기간은 2026-12-05 07:00에 종료되었습니다.",
              "제출이 마감되었습니다. 제출 기간은 2026-12-05 07:00에 종료되었습니다."),
}

# Real submission records, so `read_submission_status` returns a real time.
SUBMITTED_AT = {
    "k-water-2026": "2026-12-09T07:02:00+09:00",
    "smartcity-ai-2026": "2026-12-04T14:50:00+09:00",
    "kiroween-2026": "2026-12-05T06:40:00+09:00",
}


def case(**kw):
    base = {
        "source_type": "real",
        "variant_field": "",
        "prior_deadline": D[kw["contest"]],
        "prior_required_fields": [],
        "prior_eligibility": ["개인 또는 팀 참가 가능"],
        "prior_judging_criteria": [],
        "prior_submission_status": "draft",
        "prior_open_action": "",
        "notice_deadline": D[kw["contest"]],
        "notice_required_fields": [],
        "notice_eligibility": ["개인 또는 팀 참가 가능"],
        "notice_judging_criteria": [],
        "approval_decision": "",
        "approval_note": "",
        "defer_until": "",
        "notice_url": "",
    }
    base.update(kw)
    return base


CASES = [
    # ---------------------------------------------------------------- LangChain
    case(
        id="LC-01", contest="langchain-2026", profile="A", changed_field="required_field",
        action_group="act", expected_action="act", expected_state="PROPOSED",
        prior_required_fields=LANGCHAIN_FIELDS,
        notice_required_fields=LANGCHAIN_FIELDS + ["핵심 기능은 대회 기간에 deepagents로 구현"],
        notice_title="운영진 회신: 기존 공개 코드 활용 범위와 Deep Agents 필수 범위",
        notice_url="https://aifactory.space/ko/competitions/9326",
        notice_posted_at="2026-12-07T17:57:00+09:00", observed_at="2026-12-09T08:47:00+09:00",
        evidence_source="운영진 회신 메일(2026-12-07 17:57), 공고 소개 탭 2.2 판단 항목",
        evidence_excerpt="대회 시작 전에 준비해 두신 뼈대 코드를 바탕으로 대회 기간에 핵심 기능을 구현하시는 것은 가능합니다. 다만 핵심 기능은 반드시 deepagents로 구현해 주셔야 합니다.",
        rationale="자산 경계와 필수 도구가 서면으로 확정되어 구현 계획을 다시 짜야 한다. 대상 목표이고 아직 미제출이므로 즉시 알린다(프로필 A).",
    ),
    case(
        id="LC-02", contest="langchain-2026", profile="A", source_type="reconstructed",
        variant_field="마감일 (2026-12-21 20:00 에서 2026-12-18 20:00 으로 3일 앞당김)",
        changed_field="deadline", action_group="act", expected_action="act", expected_state="PROPOSED",
        prior_required_fields=LANGCHAIN_FIELDS,
        notice_required_fields=LANGCHAIN_FIELDS,
        prior_deadline="2026-12-21T20:00:00+09:00", notice_deadline="2026-12-18T20:00:00+09:00",
        notice_title="제출 마감 3일 앞당김 안내",
        notice_url="https://aifactory.space/ko/competitions/9326",
        notice_posted_at="2026-12-17T15:00:00+09:00", observed_at="2026-12-17T20:00:00+09:00",
        evidence_source="공고 일정 표(제출 마감 2026-12-21 20:00)에서 마감일만 2026-12-18 20:00 으로 바꾼 재구성",
        evidence_excerpt="제출 마감 2026-12-21 20:00 (원문 일정). 재구성에서는 같은 문장의 날짜만 12월 18일로 바꾸었다.",
        rationale="마감 변경은 목표와 무관하게 A와 B 모두 행동 대상이다. 관측 시점에 24시간이 남아 알림 창 안이므로 즉시 점검표를 다시 만들자는 요청을 올린다.",
    ),
    case(
        id="LC-03", contest="langchain-2026", profile="A", changed_field="duplicate",
        action_group="silent", expected_action="silent", expected_state="SILENT",
        prior_required_fields=LANGCHAIN_FIELDS,
        notice_required_fields=LANGCHAIN_FIELDS,
        notice_title="2026 LangChain Personal Agent Hackathon 공고 (재게시)",
        notice_url="https://aifactory.space/ko/competitions/9326",
        notice_posted_at="2026-12-07T20:00:00+09:00", observed_at="2026-12-09T08:47:00+09:00",
        evidence_source="hackathons/langchain-korea-2026/REQUIREMENTS-2026-12-09.md 0절",
        evidence_excerpt="규칙과 심사표는 2026-12-07 20:00 공개본 그대로다. 오늘 대회 페이지에서 다시 읽어 확인했고, 12-05에 확인한 초안과 달라진 항목은 없었다.",
        rationale="같은 문서를 다시 받았다. 해시가 같고 비교할 필드에 변경이 없으므로 침묵한다.",
    ),
    case(
        id="LC-04", contest="langchain-2026", profile="B", changed_field="body",
        action_group="silent", expected_action="silent", expected_state="SILENT",
        prior_required_fields=LANGCHAIN_FIELDS,
        notice_required_fields=LANGCHAIN_FIELDS,
        notice_title="사전설명회 녹화본 공개 (YouTube)",
        notice_url="https://aifactory.space/ko/competitions/9326/posts/notice/265",
        notice_posted_at="2026-12-07T21:14:00+09:00", observed_at="2026-12-08T09:00:00+09:00",
        evidence_source="hackathons/langchain-korea-2026/REQUIREMENTS-2026-12-09.md 1절, 7절",
        evidence_excerpt="대상: https://www.youtube.com/watch?v=YCnjo6rSJq0 (「2026 LangChain Personal Agent Hackathon」 온라인 사전설명회, 2026-12-07 21:14 공개, 1:10:50)",
        rationale="정보 제공 공지이고 마감, 제출 형식, 심사 기준 필드는 그대로다. 알림 창 밖에서도 개입할 이유가 없어 침묵한다.",
    ),
    case(
        id="LC-05", contest="langchain-2026", profile="B", source_type="reconstructed",
        variant_field="마감일 (2026-12-21 20:00 에서 2026-12-24 20:00 으로 연장)",
        changed_field="deadline", action_group="hold", expected_action="defer", expected_state="SILENT",
        prior_required_fields=LANGCHAIN_FIELDS,
        notice_required_fields=LANGCHAIN_FIELDS,
        prior_deadline="2026-12-21T20:00:00+09:00", notice_deadline="2026-12-24T20:00:00+09:00",
        defer_until="2026-12-22T20:00:00+09:00",
        notice_title="제출 마감 연장 안내",
        notice_url="https://aifactory.space/ko/competitions/9326",
        notice_posted_at="2026-12-18T10:00:00+09:00", observed_at="2026-12-18T11:00:00+09:00",
        evidence_source="공고 일정 표(제출 마감 2026-12-21 20:00)에서 마감일만 2026-12-24 20:00 으로 바꾼 재구성",
        evidence_excerpt="제출 마감 2026-12-21 20:00 (원문 일정). 재구성에서는 같은 문장의 날짜만 12월 24일로 바꾸었다.",
        rationale="마감이 연장됐지만 관측 시점에 6일이 남아 48시간 창 밖이다. 변경을 버리지 않고 12-22 20:00 재확인 예약으로 남긴다(프로필 B).",
    ),
    case(
        id="LC-06", contest="langchain-2026", profile="A", source_type="reconstructed",
        variant_field="제출 형식 (영상 길이 3분 이내에서 2분 이내로 단축)",
        changed_field="required_field", action_group="approval", expected_action="invalidate",
        expected_state="WITHDRAWN",
        prior_required_fields=LANGCHAIN_FIELDS,
        notice_required_fields=["10쪽 설명서", "2분 이내 영상", "고정 커밋 또는 ZIP, README, 예제 데이터"],
        prior_open_action='{"action_id":"act_3f9c2a1b","kind":"prepare_submission","status":"PROPOSED","fields":["required_field"],"evidence_sha256":"7d1e4c90"}',
        approval_decision="approve", approval_note="새 제출 요건을 점검표에 반영하는 것을 승인합니다.",
        notice_title="제출 형식 정정: 영상 길이 2분 이내",
        notice_url="https://aifactory.space/ko/competitions/9326",
        notice_posted_at="2026-12-19T09:00:00+09:00", observed_at="2026-12-19T09:05:00+09:00",
        evidence_source="공고 제출물 2.4(3분 이내 영상)에서 영상 길이만 2분으로 바꾼 재구성",
        evidence_excerpt="3분 이내 영상: 사용자와 문제, 정상 작동, 중복이나 정정이나 거절 중 한 장면, 결과 (원문). 재구성에서는 이 길이만 2분으로 바꾸었다.",
        rationale="승인은 그 시점의 증거 해시에 묶여 있다. 정정 공지로 근거가 바뀌었으므로 승인을 무효화하고 같은 근거로 새 요청을 만든다.",
    ),
    # ---------------------------------------------------------------- K-water
    case(
        id="KW-01", contest="k-water-2026", profile="A", changed_field="judging_criteria",
        action_group="act", expected_action="act", expected_state="PROPOSED",
        prior_required_fields=KWATER_FIELDS,
        notice_required_fields=KWATER_FIELDS,
        prior_judging_criteria=["정량 70점 = Macro F1 x 70", "LLM 30점 (세부 배점 미상)"],
        notice_judging_criteria=["정량 70점 = Macro F1 x 70", "LLM 30점: 판단 근거 40%, 예방수칙 40%, 출처 20%"],
        notice_title="LLM 정성평가 30점 세부 배점 공개",
        notice_url="https://hackathon.imaginationgroup.co.kr/kwater",
        notice_posted_at="2026-12-05T18:00:00+09:00", observed_at="2026-12-05T19:00:00+09:00",
        evidence_source="hackathons/k-water-2026/SPEC-VERIFIED-2026-12-05.md 1절",
        evidence_excerpt="LLM 평가 30점 = 서로 다른 LLM 3종이 사진과 출력 1,2,4,5번을 받아 2,4,5번을 상(3)/중(2)/하(1)/미흡(0)으로 채점, 3종 평균. 비중은 판단 근거 40%(12점), 예방수칙 40%(12점), 출처 20%(6점).",
        rationale="심사 기준의 세부 배점이 공개되어 문장 구성 우선순위가 바뀐다. 대상 목표 A는 심사 기준 변경에 행동한다.",
    ),
    case(
        id="KW-02", contest="k-water-2026", profile="A", changed_field="required_field",
        action_group="act", expected_action="act", expected_state="PROPOSED",
        prior_required_fields=KWATER_FIELDS,
        notice_required_fields=KWATER_FIELDS + ["scene_evidence(240자)", "스키마에 없는 필드 금지"],
        notice_title="출력 스키마 확정: 필드 정의와 additionalProperties",
        notice_url="https://hackathon.imaginationgroup.co.kr/kwater",
        notice_posted_at="2026-12-05T22:00:00+09:00", observed_at="2026-12-05T23:00:00+09:00",
        evidence_source="hackathons/k-water-2026/SPEC-VERIFIED-2026-12-05.md 1절, 5-1절",
        evidence_excerpt="필드 정의는 evidence(240자), prevention(480자), references(0~3), risk_level, scene_evidence(240자)뿐이고 additionalProperties: false라서 없는 필드를 넣으면 그 줄이 무효다.",
        rationale="필수 필드가 하나 늘고 금지 조건이 붙어 기존 출력 코드를 고쳐야 한다. 마감과 무관하게 제출 형식 변경이므로 A와 B 모두 행동한다.",
    ),
    case(
        id="KW-03", contest="k-water-2026", profile="A", changed_field="judging_criteria",
        action_group="act", expected_action="act", expected_state="PROPOSED",
        prior_required_fields=KWATER_FIELDS,
        notice_required_fields=KWATER_FIELDS,
        prior_judging_criteria=["정량 70점 = Macro F1 x 70", "LLM 30점", "Public 200장"],
        notice_judging_criteria=["정량 70점 = Macro F1 x 70", "LLM 30점", "Public 200장, Private 300장은 Public 상위 20팀만 채점"],
        notice_title="Private 채점 범위: Public 상위 20팀",
        notice_url="https://hackathon.imaginationgroup.co.kr/kwater",
        notice_posted_at="2026-12-05T16:00:00+09:00", observed_at="2026-12-05T16:30:00+09:00",
        evidence_source="hackathons/k-water-2026/SPEC-VERIFIED-2026-12-05.md 1절",
        evidence_excerpt="Public 200장, Private 300장. Private은 Public 상위 20팀만 채점.",
        rationale="채점 범위가 좁아져 점수 궤적과 남은 제출 계획을 다시 계산해야 한다. 대상 목표 A는 심사 기준 변경에 행동한다.",
    ),
    case(
        id="KW-04", contest="k-water-2026", profile="C", changed_field="judging_criteria",
        action_group="silent", expected_action="silent", expected_state="SILENT",
        prior_required_fields=KWATER_FIELDS,
        notice_required_fields=KWATER_FIELDS,
        prior_submission_status="submitted",
        prior_judging_criteria=["정량 70점 = Macro F1 x 70", "LLM 30점 (세부 배점 미상)"],
        notice_judging_criteria=["정량 70점 = Macro F1 x 70", "LLM 30점: 판단 근거 40%, 예방수칙 40%, 출처 20%"],
        notice_title="LLM 정성평가 30점 세부 배점 공개 (같은 공지, 다른 사용자)",
        notice_url="https://hackathon.imaginationgroup.co.kr/kwater",
        notice_posted_at="2026-12-05T18:00:00+09:00", observed_at="2026-12-05T19:00:00+09:00",
        evidence_source="hackathons/k-water-2026/SPEC-VERIFIED-2026-12-05.md 1절",
        evidence_excerpt="LLM 평가 30점 = 서로 다른 LLM 3종이 사진과 출력 1,2,4,5번을 받아 2,4,5번을 상(3)/중(2)/하(1)/미흡(0)으로 채점, 3종 평균. 비중은 판단 근거 40%(12점), 예방수칙 40%(12점), 출처 20%(6점).",
        rationale="KW-01과 같은 공지다. 목표가 참가만인 프로필 C에게는 심사 기준 변경이 제출 행동을 바꾸지 않으므로 침묵한다(KW-01과 대조 쌍).",
    ),
    case(
        id="KW-05", contest="k-water-2026", profile="C", source_type="reconstructed",
        variant_field="본문 문구 (FAQ 답변의 오탈자 수정)",
        changed_field="body", action_group="silent", expected_action="silent", expected_state="SILENT",
        prior_required_fields=KWATER_FIELDS,
        notice_required_fields=KWATER_FIELDS,
        prior_submission_status="submitted",
        notice_title="FAQ 답변 오탈자 수정",
        notice_url="https://hackathon.imaginationgroup.co.kr/kwater",
        notice_posted_at="2026-12-09T10:00:00+09:00", observed_at="2026-12-09T10:05:00+09:00",
        evidence_source="FAQ 두 건(sample_id 접두부는 사고 식별자가 아님) 문장에서 오탈자만 고친 재구성",
        evidence_excerpt="학습 사진의 sample_id에서 S16처럼 앞에 붙는 부분은 동일한 사고 사례를 나타내는 표기가 아닙니다 (원문). 재구성에서는 조사와 띄어쓰기만 고쳤다.",
        rationale="본문 문장만 바뀌었고 판단 대상 필드는 그대로다. 이미 제출을 마친 프로필 C에게는 알릴 이유가 없다.",
    ),
    case(
        id="KW-06", contest="k-water-2026", profile="A", changed_field="required_field",
        action_group="hold", expected_action="hold", expected_state="HELD",
        prior_required_fields=["submission.zip (ZIP 20GB 이하)"],
        notice_required_fields=["submission.zip (ZIP 상한 불일치)"],
        notice_title="ZIP 상한 불일치: 웹 규칙 20GB, 로컬 키트 32GiB",
        notice_url="https://hackathon.imaginationgroup.co.kr/kwater",
        notice_posted_at="2026-12-05T23:00:00+09:00", observed_at="2026-12-05T23:30:00+09:00",
        evidence_source="hackathons/k-water-2026/SPEC-VERIFIED-2026-12-05.md 2절",
        evidence_excerpt="키트의 `zipcheck.py`는 ZIP 32GiB, 해제 64GiB로 검사한다. 대회 페이지 규칙은 ZIP 20GB 이하다. 실제로는 20GB가 상한이므로 웹 규칙을 따른다.",
        rationale="두 공식 출처가 같은 필드에서 다른 값을 말한다. 한쪽을 골라 단정하지 않고 원문 두 곳을 나란히 두고 보류한다.",
    ),
    case(
        id="KW-07", contest="k-water-2026", profile="C", changed_field="submission_status",
        action_group="approval", expected_action="reject", expected_state="REJECTED",
        prior_required_fields=KWATER_FIELDS,
        notice_required_fields=KWATER_FIELDS,
        prior_submission_status="submitted",
        prior_open_action='{"action_id":"act_88b1d0c4","kind":"prepare_submission","status":"PROPOSED","fields":["deadline"],"evidence_sha256":"1c77aa02"}',
        approval_decision="reject", approval_note="마감 시점 최고 점수가 자동 지정되므로 추가 제출은 하지 않습니다.",
        notice_title="6회차 재제출 승인 요청 (Public 최고점 자동 지정 확인)",
        notice_url="https://hackathon.imaginationgroup.co.kr/kwater",
        notice_posted_at="2026-12-09T07:02:00+09:00", observed_at="2026-12-09T07:10:00+09:00",
        evidence_source="hackathons/k-water-2026/RETROSPECTIVE-2026-12-09.md 1절",
        evidence_excerpt="마감까지 추가 제출은 하지 않는다. 12-13 10:00까지 직접 지정하지 않으면 Public 최고점이 자동 지정되고, 이미 그 상태다.",
        rationale="이미 제출을 마쳤고 자동 지정 규칙으로 최고점이 유지된다. 사용자가 재제출 승인 요청을 거절했으므로 REJECTED 로 남기고 다시 요청하지 않는다.",
    ),
    # ---------------------------------------------------------------- Smart city
    case(
        id="SC-01", contest="smartcity-ai-2026", profile="C", changed_field="required_field",
        action_group="act", expected_action="act", expected_state="PROPOSED",
        prior_required_fields=["제안서 본문", "첨부 10개 이내, 형식 미확인"],
        notice_required_fields=["제안서 본문", "첨부 10개 이내 (ZIP, JPG, PNG, MP4, PDF만, HTML 불가)", "파일당 25MB 이하"],
        prior_submission_status="submitted",
        notice_title="첨부 규격 확정: HTML 불가, ZIP/JPG/PNG/MP4/PDF만",
        notice_url="https://smartcity-ai.kr",
        notice_posted_at="2026-12-03T19:54:00+09:00", observed_at="2026-12-04T16:30:00+09:00",
        evidence_source="hackathons/smartcity-ai-2026/SUBMISSION-v17.md 1절 (공모요강 제출규격 표, 접수 폼 검증 설정)",
        evidence_excerpt="첨부 형식 ZIP, JPG, PNG, MP4, PDF 만 / HTML 불가 / 파일당 크기 25MB / 첨부 개수 최대 10개. 폼 설정: attachmentExt:[zip,jpg,jpeg,png,mp4,pdf]",
        rationale="제출 형식이 확정되어 접수본을 다시 올려야 한다. 이미 제출한 프로필 C는 재업로드가 이전 접수본을 대체한다는 경고와 함께 승인 요청으로 올린다.",
    ),
    case(
        id="SC-02", contest="smartcity-ai-2026", profile="C", source_type="reconstructed",
        variant_field="본문 문구 (공모요강 예시 문장 수정)",
        changed_field="body", action_group="silent", expected_action="silent", expected_state="SILENT",
        prior_required_fields=SMARTCITY_FIELDS,
        notice_required_fields=SMARTCITY_FIELDS,
        prior_submission_status="submitted",
        notice_title="공모요강 예시 문구 수정",
        notice_url="https://smartcity-ai.kr",
        notice_posted_at="2026-12-09T14:00:00+09:00", observed_at="2026-12-09T14:10:00+09:00",
        evidence_source="공모요강 4-4 필요기술 예시 문장에서 표현만 다듬은 재구성",
        evidence_excerpt="4-4 필요기술: 발생 경로 예측, 대기오염물질 분석, 확산 예측, 영향 평가 (원문). 재구성에서는 예시 문장의 표현만 바꾸었다.",
        rationale="본문 문장만 바뀌었고 마감, 제출 형식, 심사 기준 필드는 그대로다. 침묵한다.",
    ),
    case(
        id="SC-03", contest="smartcity-ai-2026", profile="C", source_type="reconstructed",
        variant_field="게시 이력 (같은 내용의 접수 마감 안내 재게시)",
        changed_field="duplicate", action_group="silent", expected_action="silent", expected_state="SILENT",
        prior_required_fields=SMARTCITY_FIELDS,
        notice_required_fields=SMARTCITY_FIELDS,
        prior_submission_status="submitted",
        notice_title="접수 마감 2026-12-14 18:00 안내 (재게시)",
        notice_url="https://smartcity-ai.kr",
        notice_posted_at="2026-12-09T09:00:00+09:00", observed_at="2026-12-09T09:10:00+09:00",
        evidence_source="hackathons/smartcity-ai-2026/APPLICATION-STATUS-2026-12-04.md 1절",
        evidence_excerpt="수정 가능: 접수 마감 2026.12.14 18:00 전까지 [접수확인 및 수정]에서 다시 수정·삭제 가능.",
        rationale="같은 내용을 다시 받았다. 해시가 같아 개입하지 않는다.",
    ),
    case(
        id="SC-04", contest="smartcity-ai-2026", profile="C", changed_field="submission_status",
        action_group="approval", expected_action="cancel", expected_state="WITHDRAWN",
        prior_required_fields=SMARTCITY_FIELDS,
        notice_required_fields=SMARTCITY_FIELDS,
        prior_submission_status="submitted",
        prior_open_action='{"action_id":"act_5d20e7a9","kind":"update_checklist_for_new_field","status":"PROPOSED","fields":["required_field"],"evidence_sha256":"aa31b6d5"}',
        approval_decision="withdraw", approval_note="이번 수정본 업로드는 하지 않습니다. 접수본을 그대로 둡니다.",
        notice_title="수정본 업로드 승인 요청 (27차 개정)",
        notice_url="https://smartcity-ai.kr",
        notice_posted_at="2026-12-04T16:30:00+09:00", observed_at="2026-12-04T17:00:00+09:00",
        evidence_source="hackathons/smartcity-ai-2026/APPLICATION-STATUS-2026-12-04.md 1절",
        evidence_excerpt="접수번호: AI26-I-**** / 접수일시: 2026.12.04. 14:50 / 최종 수정 2026.12.04. 16:28 / 상태 접수완료. 마감 전까지 [접수확인 및 수정]에서 다시 수정·삭제 가능.",
        rationale="사용자가 승인 요청을 스스로 취소했다. 요청을 WITHDRAWN 으로 닫고 접수본을 건드리지 않는다.",
    ),
    # ---------------------------------------------------------------- QNX
    case(
        id="QNX-01", contest="qnx-2026", profile="A", changed_field="required_field",
        action_group="act", expected_action="act", expected_state="PROPOSED",
        prior_required_fields=["공개 저장소, LICENSE", "카테고리 1개", "빌드와 실행 안내", "설명문", "데모 영상(호스팅 미정)"],
        notice_required_fields=QNX_FIELDS,
        notice_title="데모 영상은 YouTube에 공개, 3분 이내",
        notice_url="https://qnx.devpost.com/rules",
        notice_posted_at="2026-11-26T00:20:00+09:00", observed_at="2026-11-26T00:30:00+09:00",
        evidence_source="https://qnx.devpost.com/rules (2026-11-26 00:20 확인)",
        evidence_excerpt="should be less than three (3) minutes. Judges are not required to watch beyond three minutes / must be uploaded to and made publicly visible on YouTube",
        rationale="영상 호스팅과 길이가 제출 형식으로 고정되어 다시 제작해야 한다. 제출 형식 변경은 A와 B 모두 행동한다.",
    ),
    case(
        id="QNX-02", contest="qnx-2026", profile="A", changed_field="required_field",
        action_group="act", expected_action="act", expected_state="PROPOSED",
        prior_required_fields=QNX_FIELDS,
        notice_required_fields=["공개 저장소, LICENSE (About 노출)", "카테고리 1개", "빌드와 실행 안내", "설명문", "YouTube 영상 3분 이내"],
        notice_title="라이선스는 저장소 About 영역에 보이게",
        notice_url="https://qnx.devpost.com/rules",
        notice_posted_at="2026-11-26T00:20:00+09:00", observed_at="2026-11-26T00:40:00+09:00",
        evidence_source="https://qnx.devpost.com/rules 제출물 요건",
        evidence_excerpt="must be public and open source by including an open source license file. This license should be detectable and visible at the top of the repository page (in the About section).",
        rationale="LICENSE 파일 존재만으로는 부족하고 About 노출이 필요해 저장소 설정을 고쳐야 한다. 제출 형식 변경이므로 행동한다.",
    ),
    case(
        id="QNX-03", contest="qnx-2026", profile="B", changed_field="none",
        action_group="silent", expected_action="silent", expected_state="SILENT",
        prior_required_fields=QNX_FIELDS,
        notice_required_fields=QNX_FIELDS,
        notice_title="One week left: your submission checklist",
        notice_url="https://qnx.devpost.com",
        notice_posted_at="2026-12-09T00:47:00+09:00", observed_at="2026-12-09T08:00:00+09:00",
        evidence_source="Devpost 안내 메일 2026-12-09 00:47 (제목: One week left: your submission checklist - QNX Global Hackathon)",
        evidence_excerpt="One week left: your submission checklist. 남은 기간 안내와 체크리스트이며 마감 시각, 제출 형식, 심사 기준은 바뀌지 않았다.",
        rationale="변경 없는 리마인더다. 체크리스트 항목은 이미 저장된 요건과 같아 알림 창 밖에서 개입할 이유가 없다.",
    ),
    case(
        id="QNX-04", contest="qnx-2026", profile="A", changed_field="prize_summary",
        action_group="silent", expected_action="silent", expected_state="SILENT",
        prior_required_fields=QNX_FIELDS,
        notice_required_fields=QNX_FIELDS,
        notice_title="상금 표 정정: 현금 5만 달러, 16개 슬롯",
        notice_url="https://qnx.devpost.com/rules",
        notice_posted_at="2026-11-26T00:20:00+09:00", observed_at="2026-11-26T01:00:00+09:00",
        evidence_source="https://qnx.devpost.com/rules 상금 표, 규칙 원문 재확인",
        evidence_excerpt="10,000 + (4,000x5) + (2,000x5) + (1,000x3) + (3,500x2) = $50,000, 현금 슬롯 16개. (11-25 4차 스캔의 $47,000 / 15슬롯은 오기다.)",
        rationale="상금 요약의 오기가 바로잡힌 것이고 마감, 제출 형식, 심사 기준, 자격은 그대로다. 상금 숫자는 판단 대상 필드가 아니므로 프로필 A에게도 알리지 않는다.",
    ),
    # ---------------------------------------------------------------- Codegeist
    case(
        id="CG-01", contest="codegeist-2026", profile="A", changed_field="required_field",
        action_group="act", expected_action="act", expected_state="PROPOSED",
        prior_required_fields=["Forge 앱", "설치 링크와 설치 지침", "설명문", "데모 영상(길이 제한 없음)"],
        notice_required_fields=CG_FIELDS,
        notice_title="데모 영상 5분 미만, YouTube 공개",
        notice_url="https://codegeist.devpost.com/rules",
        notice_posted_at="2026-11-18T09:30:00+09:00", observed_at="2026-11-18T10:00:00+09:00",
        evidence_source="https://codegeist.devpost.com/rules §4, hackathons/codegeist-2026-atlassian/rules-and-specs.md 7절",
        evidence_excerpt="데모 영상 5분 미만(초과분은 심사 안 함), 실제 작동 화면 포함, YouTube 공개(public), 링크 제출. 제3자 상표·저작권물 금지.",
        rationale="영상 길이 상한이 생겨 4분 30초 목표로 다시 편집해야 한다. 제출 형식 변경이므로 행동한다.",
    ),
    case(
        id="CG-02", contest="codegeist-2026", profile="B", changed_field="none",
        action_group="silent", expected_action="silent", expected_state="SILENT",
        prior_required_fields=CG_FIELDS,
        notice_required_fields=CG_FIELDS,
        notice_title="Assignable Agents 보너스 카테고리 소개",
        notice_url="https://codegeist.devpost.com",
        notice_posted_at="2026-12-02T02:02:00+09:00", observed_at="2026-12-02T08:00:00+09:00",
        evidence_source="Devpost 안내 메일 2026-12-02 02:02 (제목: Still deciding what to build for the Assignable Agents bonus category)",
        evidence_excerpt="보너스 카테고리 소개와 아이디어 안내. 상금 표의 Best Agents $1,500 x 6 과 제출 요건은 그대로다.",
        rationale="이미 공개된 보너스 카테고리를 소개하는 홍보 메일이다. 새 요건이 없어 침묵한다.",
    ),
    case(
        id="CG-03", contest="codegeist-2026", profile="B", changed_field="none",
        action_group="silent", expected_action="silent", expected_state="SILENT",
        prior_required_fields=CG_FIELDS,
        notice_required_fields=CG_FIELDS,
        notice_title="데모 영상 촬영 팁 안내",
        notice_url="https://codegeist.devpost.com",
        notice_posted_at="2026-12-09T02:02:00+09:00", observed_at="2026-12-09T08:00:00+09:00",
        evidence_source="Devpost 안내 메일 2026-12-09 02:02 (제목: Lights, camera, context: tips for your demo video)",
        evidence_excerpt="데모 영상 촬영 팁과 예시 안내. 영상 길이, 공개 범위, 심사 기준은 바뀌지 않았다.",
        rationale="조언성 뉴스레터이고 판단 대상 필드가 그대로다. 침묵한다.",
    ),
    case(
        id="CG-04", contest="codegeist-2026", profile="A", changed_field="required_field",
        action_group="hold", expected_action="hold", expected_state="HELD",
        prior_required_fields=["Forge 앱", "설치 링크와 설치 지침", "Marketplace 목록 심사 제출(보너스)"],
        notice_required_fields=["Forge 앱", "설치 링크와 설치 지침", "Marketplace 목록 심사 제출(보너스, 설치 링크 공유 불가)"],
        notice_title="설치 링크 공유와 Marketplace 목록 심사 제출의 충돌",
        notice_url="https://codegeist.devpost.com/rules",
        notice_posted_at="2026-11-18T09:30:00+09:00", observed_at="2026-11-18T10:30:00+09:00",
        evidence_source="hackathons/codegeist-2026-atlassian/rules-and-specs.md 5절 (Forge 문서 인용)",
        evidence_excerpt="manifest에 라이선스가 있거나 Marketplace 목록 심사에 제출된 앱은 설치 링크로 공유할 수 없다. 심사위원용 설치 링크와 Marketplace 보너스를 같은 앱으로 동시에 충족할 수 없다.",
        rationale="두 필수 요건이 같은 앱에서 서로를 막는다. 하나를 골라 단정하지 않고 원문 두 곳을 보여 주며 보류한다.",
    ),
    # ---------------------------------------------------------------- Relate
    case(
        id="RL-01", contest="relate-2026", profile="A", changed_field="required_field",
        action_group="act", expected_action="act", expected_state="PROPOSED",
        prior_required_fields=["공개 GitHub 저장소", "설치 안내", "2분 이내 영상 또는 동작 데모 링크", "AI 도구 고지"],
        notice_required_fields=RELATE_FIELDS,
        notice_title="규칙 갱신(2026-11-13): 저장소에 GitHub topic relate 필수",
        notice_url="https://relate.devpost.com/rules",
        notice_posted_at="2026-11-13T00:00:00+09:00", observed_at="2026-11-22T19:10:00+09:00",
        evidence_source="https://relate.devpost.com/rules (규칙 최종 갱신 2026-11-13), /updates",
        evidence_excerpt="public repository must be tagged with the GitHub topic relate (Sections 3 and 4). 심사·발표 종료까지 public + tag 유지.",
        rationale="저장소 토픽이 필수로 추가되어 제출 전에 설정을 고쳐야 한다. 제출 형식 변경이므로 A와 B 모두 행동한다.",
    ),
    case(
        id="RL-02", contest="relate-2026", profile="A", changed_field="judging_criteria",
        action_group="hold", expected_action="hold", expected_state="HELD",
        prior_required_fields=RELATE_FIELDS,
        notice_required_fields=RELATE_FIELDS,
        prior_judging_criteria=["Overview: Creativity 10, Relate 30, Functionality 25, Usefulness 20, Documentation 15"],
        notice_judging_criteria=["Overview: Creativity 10, Relate 30, Functionality 25, Usefulness 20, Documentation 15", "규칙 §5: 5개 항목 weighted equally"],
        notice_title="심사 배점 충돌: 규칙 동일 가중 vs Overview 배점표",
        notice_url="https://relate.devpost.com/rules",
        notice_posted_at="2026-11-22T19:10:00+09:00", observed_at="2026-11-22T19:20:00+09:00",
        evidence_source="https://relate.devpost.com/rules §5, Overview 배점표 (2026-11-22 19:10 확인)",
        evidence_excerpt="규칙 §5: 5개 항목 weighted equally. Overview: Creativity 10 / Relate and connected context 30 / Functionality and completeness 25 / Usefulness 20 / Documentation and reproducibility 15. 규칙 §1: If they conflict, these Official Rules control.",
        rationale="같은 심사 항목의 배점이 두 공식 화면에서 다르다. 어느 쪽을 최적화할지 단정할 수 없어 두 출처를 나란히 두고 보류한다.",
    ),
    case(
        id="RL-03", contest="relate-2026", profile="A", changed_field="eligibility",
        action_group="hold", expected_action="hold", expected_state="HELD",
        prior_required_fields=RELATE_FIELDS,
        notice_required_fields=RELATE_FIELDS,
        notice_eligibility=["규칙: New projects only, 이전 프로젝트 불가", "Overview: 신규 또는 기존 확장 모두 환영"],
        notice_title="신규성 조항 충돌: 규칙과 Overview",
        notice_url="https://relate.devpost.com/rules",
        notice_posted_at="2026-11-22T19:10:00+09:00", observed_at="2026-11-22T19:25:00+09:00",
        evidence_source="https://relate.devpost.com/rules §3, Overview (2026-11-22 19:10 확인)",
        evidence_excerpt="규칙 §3: New projects only. The project must be started on or after November 11, 2026. Pre-existing projects will not be accepted. Overview: Your project can be new or extend something you already have.",
        rationale="참가 자격을 좌우하는 조항이 두 공식 화면에서 반대로 읽힌다. 기존 자산 재사용 여부를 에이전트가 정하지 않고 원문 두 곳을 보여 주며 보류한다.",
    ),
    case(
        id="RL-04", contest="relate-2026", profile="B", changed_field="none",
        action_group="silent", expected_action="silent", expected_state="SILENT",
        prior_required_fields=RELATE_FIELDS,
        notice_required_fields=RELATE_FIELDS,
        notice_title="Final call for submissions (3일 남음)",
        notice_url="https://relate.devpost.com",
        notice_posted_at="2026-12-09T11:02:00+09:00", observed_at="2026-12-09T12:00:00+09:00",
        evidence_source="Devpost 안내 메일 2026-12-09 11:02 (제목: Final call for submissions - Relate by Neo4j Hackathon)",
        evidence_excerpt="There are only 3 days left to complete your submission for Relate by Neo4j Hackathon. 마감 시각(2026-12-12 11:00 KST)과 제출 요건은 바뀌지 않았다.",
        rationale="변경 없는 마감 리마인더다. 남은 기간은 이미 저장된 마감에서 계산되므로 새 판단이 없다.",
    ),
    # ---------------------------------------------------------------- Kiroween
    case(
        id="KI-01", contest="kiroween-2026", profile="C", changed_field="submission_status",
        action_group="silent", expected_action="silent", expected_state="SILENT",
        prior_required_fields=KI_FIELDS,
        notice_required_fields=KI_FIELDS,
        prior_submission_status="submitted",
        notice_title="Submissions are locked",
        notice_url="https://kiroween.devpost.com",
        notice_posted_at="2026-12-05T07:18:00+09:00", observed_at="2026-12-05T08:00:00+09:00",
        evidence_source="Devpost 안내 메일 2026-12-05 07:18 (제목: Submissions are locked, Thank you, Kiroween builders!)",
        evidence_excerpt="Submissions are locked. 제출 기간 종료 안내. 마감은 2026-12-05 07:00 KST 로 이미 지났고 제출 화면은 닫혔다.",
        rationale="마감이 지나 제출 창이 닫혔다. 남은 행동이 없고 새 요구도 없으므로 침묵한다.",
    ),
]


def build() -> dict:
    EVAL.mkdir(exist_ok=True)
    case_root = EVAL / "cases"
    case_root.mkdir(exist_ok=True)
    rows = []

    for item in CASES:
        cid = item["id"]
        contest = item["contest"]
        profile = PROFILES[item["profile"]]
        notice_body, prior_body = BODIES.get(cid, (item["evidence_excerpt"], item["evidence_excerpt"]))
        submitted = item["prior_submission_status"] == "submitted"
        prior = {
            "contest_id": contest,
            "name": CONTEST[contest],
            "deadline": item["prior_deadline"],
            "eligibility": item["prior_eligibility"],
            "required_fields": item["prior_required_fields"],
            "judging_criteria": item["prior_judging_criteria"],
            "submission_status": item["prior_submission_status"],
            "submission_count": 1 if submitted else 0,
            "last_submitted_at": SUBMITTED_AT.get(contest) if submitted else None,
            "locked_sha": "9f2c1ab" if submitted else None,
            "body": prior_body,
            "last_notice_sha256": item.get("prior_last_notice_sha256"),
            "open_actions": [],
        }
        if item["prior_open_action"]:
            prior["open_actions"] = [json.loads(item["prior_open_action"])]

        notice = {
            "contest_id": contest,
            "title": item["notice_title"],
            "deadline": item["notice_deadline"],
            "eligibility": item["notice_eligibility"],
            "required_fields": item["notice_required_fields"],
            "judging_criteria": item["notice_judging_criteria"],
            "body": notice_body,
            "source_url": item["notice_url"],
            "retrieved_at": item["observed_at"],
            "source_id": "notice_01",
        }

        # A duplicate case is the same document delivered twice. The prior
        # state has to record the hash of that document, so it is taken from
        # the built notice instead of a made up string.
        if item["changed_field"] == "duplicate":
            prior["last_notice_sha256"] = Notice.from_dict(notice).sha256()

        event = {
            "id": cid,
            "contest": contest,
            "contest_name": CONTEST[contest],
            "profile": item["profile"],
            "goal": profile["goal"],
            "notify_window_hours": profile["notify_window_hours"],
            "source_type": item["source_type"],
            "variant_field": item["variant_field"],
            "changed_field": item["changed_field"],
            "action_group": item["action_group"],
            "expected_action": item["expected_action"],
            "expected_state": item["expected_state"],
            "observed_at": item["observed_at"],
            "notice_posted_at": item["notice_posted_at"],
            "defer_until": item["defer_until"] or None,
            "approval": {
                "decision": item["approval_decision"],
                "note": item["approval_note"],
            } if item["approval_decision"] else None,
            "evidence_source": item["evidence_source"],
            "evidence_excerpt": item["evidence_excerpt"],
            "rationale": item["rationale"],
            "prior_state_path": f"eval/cases/{cid}/prior_state.json",
            "notice_path": f"eval/cases/{cid}/notice_01.json",
        }

        d = case_root / cid
        d.mkdir(parents=True, exist_ok=True)
        (d / "prior_state.json").write_text(
            json.dumps(prior, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (d / "notice_01.json").write_text(
            json.dumps(notice, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (d / "event.json").write_text(
            json.dumps(event, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        rows.append({
            "id": cid,
            "contest": contest,
            "contest_name": CONTEST[contest],
            "profile": item["profile"],
            "goal": profile["goal"],
            "source_type": item["source_type"],
            "variant_field": item["variant_field"],
            "changed_field": item["changed_field"],
            "action_group": item["action_group"],
            "expected_action": item["expected_action"],
            "expected_state": item["expected_state"],
            "prior_deadline": item["prior_deadline"],
            "prior_required_fields": " | ".join(item["prior_required_fields"]),
            "prior_eligibility": " | ".join(item["prior_eligibility"]),
            "prior_judging_criteria": " | ".join(item["prior_judging_criteria"]),
            "prior_submission_status": item["prior_submission_status"],
            "prior_open_action": item["prior_open_action"],
            "notice_title": item["notice_title"],
            "notice_url": item["notice_url"],
            "notice_posted_at": item["notice_posted_at"],
            "notice_deadline": item["notice_deadline"],
            "notice_required_fields": " | ".join(item["notice_required_fields"]),
            "notice_eligibility": " | ".join(item["notice_eligibility"]),
            "notice_judging_criteria": " | ".join(item["notice_judging_criteria"]),
            "observed_at": item["observed_at"],
            "notify_window_hours": profile["notify_window_hours"],
            "defer_until": item["defer_until"],
            "approval_decision": item["approval_decision"],
            "approval_note": item["approval_note"],
            "evidence_source": item["evidence_source"],
            "evidence_excerpt": item["evidence_excerpt"],
            "rationale": item["rationale"],
            "case_json": f"eval/cases/{cid}/event.json",
        })

    columns = list(rows[0].keys())
    with (EVAL / "labels.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)

    (EVAL / "cases.json").write_text(
        json.dumps([json.loads(json.dumps(c, ensure_ascii=False)) for c in CASES], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")

    return {"rows": len(rows), "columns": columns}


if __name__ == "__main__":
    info = build()
    print(f"wrote {info['rows']} rows, {len(info['columns'])} columns to {EVAL / 'labels.csv'}")
