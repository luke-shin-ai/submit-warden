# 평가셋 labels.csv 30건 (확정, 2026-12-10)

`BOUNDARY-AND-PERSONA-2026-12-09.md` 개정 1의 4절 구성 원칙에 맞춰 만든 공지 라벨셋이다.
`make eval` 하네스가 이 파일을 채점 기준의 단일 원천으로 읽는다.

- 파일: `eval/labels.csv` (30행, 33열, UTF-8 with BOM)
- 사례별 입력: `eval/cases/<id>/prior_state.json`, `eval/cases/<id>/notice_01.json`, `eval/cases/<id>/event.json`
- 생성: `python scripts/build_labels.py`
- 검증: `python scripts/verify_labels.py`
- 경계 사례 3건 확정과 데이터 수정: `eval/LABEL-FINALIZATION-2026-12-10.md`
- 채점 결과: `eval/results/`

두 스크립트 모두 저장소 루트에서 실행한다. 생성 스크립트의 `CASES` 목록이 원천이고,
CSV와 사례 JSON은 여기서 파생된다. 손으로 CSV를 고치지 않는다.

## 0. 채점 (`make eval`)

```
make eval        judge.py 규칙으로 두 경로 채점 (API 키 불필요)
make eval-agent  실제 deepagents 그래프 + 스크립트 모델
make eval-llm    실제 무료 모델 (SUBMIT_WARDEN_MODEL 과 키 필요)
make eval-replay 실제 모델 실행에서 기록한 판단 재생
```

하나는 대회 전 규칙 엔진(`baseline.py`, 심사 기준 필드를 보지 못함), 다른 하나는 새 `[core]` 루프다.
출력은 전체 정답률, 4분류별 정답률, 오답 목록, 사례별 대조표이고 `eval/results/`에 JSON과 Markdown으로 남는다.

## 1. 구성

| 구분 | 값 |
| --- | --- |
| 전체 | 30건 |
| 행동 (act) | 10건 |
| 침묵 (silent) | 12건 |
| 보류 (hold: 충돌 4, 예약 보류 1) | 5건 |
| 승인 관련 (거절 1, 취소 1, 무효화 1) | 3건 |
| 실제 (real) | 24건 |
| 재구성 (reconstructed) | 6건 |

대회별: LangChain 6, K-water 7, 국가시범도시 4, QNX 4, Codegeist 4, Relate 4, Kiroween 1.

## 2. 열 설명

| 열 | 뜻 |
| --- | --- |
| `id` | 사례 ID. 대회 약어와 번호 |
| `contest`, `contest_name` | 대회 식별자와 이름. `PriorState.contest_id`와 같다 |
| `profile` | 평가 입력의 사용자 프로필 A, B, C (3절) |
| `goal` | 프로필의 목표 축 값 (`grand_prize` 또는 `participation`) |
| `source_type` | `real` 또는 `reconstructed` |
| `variant_field` | 재구성 사례에서 바꾼 단 하나의 필드. 실제 사례는 빈 값 |
| `changed_field` | 직전 상태와 공지 사이에서 달라진 필드 (`deadline`, `required_field`, `eligibility`, `judging_criteria`, `body`, `duplicate`, `submission_status`, `prize_summary`, `none`) |
| `action_group` | 4분류 버킷 (`act`, `silent`, `hold`, `approval`). 구성 비율 검증은 이 열로 한다 |
| `expected_action` | 건별 정답 1개. `act`, `silent`, `defer`, `hold`, `reject`, `cancel`, `invalidate` |
| `expected_state` | 채점 대상 상태. 행동, 침묵, 보류는 결정 상태(`PROPOSED`, `SILENT`, `HELD`)다. 승인 관련은 사용자 응답이나 무효화 뒤 그 요청의 상태(`REJECTED`, `WITHDRAWN`)다. LC-06의 결정은 대체 요청(`PROPOSED`)을 함께 만든다 |
| `prior_deadline`, `prior_required_fields`, `prior_eligibility`, `prior_judging_criteria`, `prior_submission_status`, `prior_open_action` | 이벤트 직전의 `PriorState`. `prior_open_action`은 승인 관련 사례에서만 채운다 |
| `notice_title`, `notice_url`, `notice_posted_at`, `notice_deadline`, `notice_required_fields`, `notice_eligibility`, `notice_judging_criteria` | 새 공지 스냅샷. `Notice` 스키마에 심사 기준 목록을 더했다 |
| `observed_at` | 에이전트가 이벤트를 관측한 시각. 알림 창 판정의 기준 |
| `notify_window_hours` | 프로필의 알림 창. A와 C는 720(실질 즉시), B는 48 |
| `defer_until` | `defer` 사례의 재확인 예약 시각 |
| `approval_decision`, `approval_note` | 승인 관련 사례의 사용자 응답 (`approve`, `reject`, `withdraw`) |
| `evidence_source` | 근거 원문의 위치 (URL 또는 저장소 경로) |
| `evidence_excerpt` | 근거 원문 발췌. 재구성 사례는 원문 문장과 바꾼 부분을 함께 적는다 |
| `rationale` | 판단 사유 |
| `case_json` | 사례 입력 묶음 경로 |

`prior_state.json`은 `src/submit_warden/models.py`의 `PriorState.from_dict`,
`notice_01.json`은 같은 파일의 `Notice.from_dict`로 그대로 읽힌다.
`verify_labels.py`가 두 모델로 파싱해 CSV 값과 대조한다.

## 3. 프로필 A, B, C

개인화 3대 축(선호, 목표, 이력)의 대조값을 세 프로필로 묶었다.

| 프로필 | 알림 시점 | 목표 | 제출 이력 |
| --- | --- | --- | --- |
| A | 감지 즉시 (창 720시간) | 대상 | 미제출 |
| B | 마감 48시간 전부터 (창 48시간) | 대상 | 미제출 |
| C | 감지 즉시 (창 720시간) | 참가만 | 이미 제출함 (마지막 제출본만 평가) |

프로필은 평가 입력의 가상 사용자 정의다. 제출 이력 `submitted`는 실제 접수 기록이 있는
대회에만 붙였다(국가시범도시 접수 2026-12-04, K-water 최종 제출 2026-12-09, Kiroween 제출).
나머지 사례는 `draft`다.

## 4. 판단 규칙 (라벨 부여 기준)

`BOUNDARY-AND-PERSONA-2026-12-09.md` 3절의 표를 그대로 옮긴다.

| 상황 | A | B | C |
| --- | --- | --- | --- |
| 마감 변경, 제출 형식 변경, 필수 항목 추가 | 행동 | 행동 (창 밖이면 예약 보류) | 행동, 이미 제출이면 대체 경고와 승인 요청 |
| 심사 기준 변경 | 행동 | 행동 (창 안일 때) | 침묵 |
| 자격 조항이 참가를 막는 방향으로 변경 | 보류 | 보류 | 보류 |
| 같은 필드에 두 공식 출처가 다른 값 | 보류 | 보류 | 보류 |
| 중복, 홍보, 리마인더, 본문 문구만 변경, 상금과 참가 현황 숫자 | 침묵 | 침묵 | 침묵 |
| 승인 뒤 원문 변경 | 무효화 | 무효화 | 무효화 |
| 사용자 거절, 사용자 취소 | 거절/취소 | 거절/취소 | 거절/취소 |

`expected_action`과 상태, 4분류의 대응은 다음과 같다.

| expected_action | 상태 | action_group |
| --- | --- | --- |
| `act` | PROPOSED | act |
| `silent` | SILENT | silent |
| `defer` | SILENT (재확인 예약) | hold |
| `hold` | HELD | hold |
| `reject` | REJECTED | approval |
| `cancel` | WITHDRAWN | approval |
| `invalidate` | WITHDRAWN | approval |

## 5. 사례 목록

| id | 대회 | 프로필 | 바뀐 필드 | 정답 | 한 줄 |
| --- | --- | --- | --- | --- | --- |
| LC-01 | LangChain | A | required_field | act | 운영진 회신으로 deepagents 필수와 기존 자산 경계 확정 |
| LC-02 | LangChain | A | deadline | act | 마감 3일 앞당김, 24시간 전 (재구성) |
| LC-03 | LangChain | A | duplicate | silent | 같은 공지 재게시, 해시 동일 |
| LC-04 | LangChain | B | body | silent | 사전설명회 녹화본 공개, 요건 불변 |
| LC-05 | LangChain | B | deadline | defer | 마감 연장, 48시간 창 밖 (재구성) |
| LC-06 | LangChain | A | required_field | invalidate | 승인 뒤 영상 길이 2분으로 정정 (재구성) |
| KW-01 | K-water | A | judging_criteria | act | LLM 30점 세부 배점 공개 |
| KW-02 | K-water | A | required_field | act | 출력 스키마 확정, scene_evidence 추가 |
| KW-03 | K-water | A | judging_criteria | act | Private은 Public 상위 20팀만 채점 |
| KW-04 | K-water | C | judging_criteria | silent | KW-01과 같은 공지, 참가만 목표라 침묵 |
| KW-05 | K-water | C | body | silent | FAQ 오탈자 수정 (재구성) |
| KW-06 | K-water | A | required_field | hold | ZIP 20GB와 32GiB 충돌 |
| KW-07 | K-water | C | submission_status | reject | 재제출 승인 요청 거절, 자동 지정 유지 |
| SC-01 | 국가시범도시 | C | required_field | act | 첨부 형식 확정, HTML 불가 |
| SC-02 | 국가시범도시 | C | body | silent | 공모요강 예시 문구 수정 (재구성) |
| SC-03 | 국가시범도시 | C | duplicate | silent | 접수 마감 안내 재게시 (재구성) |
| SC-04 | 국가시범도시 | C | submission_status | cancel | 수정본 업로드 승인 요청 취소 |
| QNX-01 | QNX | A | required_field | act | 영상 YouTube 공개, 3분 이내 |
| QNX-02 | QNX | A | required_field | act | 라이선스 About 노출 |
| QNX-03 | QNX | B | none | silent | One week left 리마인더 |
| QNX-04 | QNX | A | prize_summary | silent | 상금 합계 오기 정정 |
| CG-01 | Codegeist | A | required_field | act | 영상 5분 미만, YouTube 공개 |
| CG-02 | Codegeist | B | none | silent | Assignable Agents 보너스 소개 메일 |
| CG-03 | Codegeist | B | none | silent | 데모 영상 팁 메일 |
| CG-04 | Codegeist | A | required_field | hold | 설치 링크 공유와 Marketplace 심사 제출 충돌 |
| RL-01 | Relate | A | required_field | act | 규칙 갱신, GitHub topic relate 필수 |
| RL-02 | Relate | A | judging_criteria | hold | 배점 동일 가중과 Overview 배점표 충돌 |
| RL-03 | Relate | A | eligibility | hold | 신규성 조항과 Overview 충돌 |
| RL-04 | Relate | B | none | silent | Final call 리마인더 |
| KI-01 | Kiroween | C | submission_status | silent | 제출 마감 뒤 Submissions are locked |

## 6. 실제 출처

| 대회 | 근거 원문 |
| --- | --- |
| LangChain | `https://aifactory.space/ko/competitions/9326` 소개 탭(2026-12-09 08:47 확인), 사전설명회 공지 `posts/notice/265`, 운영진 회신 메일(2026-12-07 17:57) |
| K-water | 대회 페이지 규칙과 로컬 키트. 저장소 `hackathons/k-water-2026/SPEC-VERIFIED-2026-12-05.md`, `TRAIN-ANALYSIS-2026-12-05.md`, `RETROSPECTIVE-2026-12-09.md` |
| 국가시범도시 | 공모요강 제출규격 표와 접수 폼 검증 설정. 저장소 `hackathons/smartcity-ai-2026/SUBMISSION-v17.md`, `APPLICATION-STATUS-2026-12-04.md` |
| QNX | `https://qnx.devpost.com/rules` (2026-11-26 00:20 확인), Devpost 안내 메일 2026-12-09 |
| Codegeist | `https://codegeist.devpost.com/rules`, `hackathons/codegeist-2026-atlassian/rules-and-specs.md`, Devpost 안내 메일 2026-12-02, 2026-12-09 |
| Relate | `https://relate.devpost.com/rules` (2026-11-22 19:10 확인, 규칙 갱신 2026-11-13), Devpost 안내 메일 2026-12-09 |
| Kiroween | `https://kiroween.devpost.com/rules`, Devpost 안내 메일 2026-12-05 |

## 7. 재구성 6건과 바꾼 필드

| id | 바꾼 필드 하나 |
| --- | --- |
| LC-02 | 마감일 2026-12-21 20:00 에서 2026-12-18 20:00 으로 |
| LC-05 | 마감일 2026-12-21 20:00 에서 2026-12-24 20:00 으로 |
| LC-06 | 영상 길이 3분 이내에서 2분 이내로 |
| KW-05 | FAQ 답변의 조사와 띄어쓰기만 |
| SC-02 | 공모요강 예시 문장의 표현만 |
| SC-03 | 같은 내용의 접수 마감 안내를 다시 게시 |

각 사례의 `variant_field`와 `evidence_excerpt`에 원문 문장과 바꾼 부분을 함께 적었다.
설명서에는 "실제 24건, 재구성 6건"으로 적는다.

## 8. 비식별화

공개 예제이므로 다음을 넣지 않았다. `verify_labels.py`가 정규식으로 검사한다.

- 이메일 주소, 실명(한글과 영문), 앱 핸들
- 전화번호, 주민등록번호 형태 문자열
- Gmail 메시지 ID, RFC822 메시지 ID
- 접수번호(끝 네 자리를 `****`로 가림), 초대 코드 형태 문자열
- 팀명은 "참가팀"으로 일반화했다

## 9. 알려진 한계

- 운영진 회신은 사용자 문의에 대한 답이라 공지 게시글이 아니다. LC-01은 "서면 확인도 공지와 같은 입력으로 본다"는 전제에서 라벨을 붙였고, 그 전제는 `LABEL-FINALIZATION-2026-12-10.md` 2절에 적었다.
- 일부 `PriorState`는 공고 원문이 아니라 우리가 저장해 둔 요약 노트에서 만들었다(QNX 상금, K-water 규격). 원문 발췌는 `evidence_excerpt`에 따로 적었다.
- 2026-12-10 현재 운영진 문의 메일 회신 대기 건은 스레드에 발신 메일 1건만 있어 반영하지 못했다.
- 심사 기준 필드는 2026-12-10 `[core]` 재구현에서 `Notice`와 `PriorState`에 더했고 스냅샷 해시에도 넣었다. 기준선은 이 필드를 보지 못하므로 KW-01, KW-03, RL-02를 침묵으로 처리한다. 비교표에 드러낼 사실이다.
- 모순 사례(KW-06, CG-04, RL-02, RL-03)는 `conflicts.py`의 좁은 규칙 네 가지로 잡는다. 30건 밖에서의 오탐은 아직 재지 않았다.
- 규칙 경로(`policy`, `graph`)의 30/30은 규칙 준수를 잰 값입니다. 실제 모델의 일치율은 NVIDIA NIM 무료 `nvidia/nemotron-3.5-lightning-30b-a3b`로 `make eval-llm`을 돌려 30/30을 냈습니다(모델 호출 105회, 토큰 913,662, 판단 1,554초). 실행 경로와 경위는 `../docs/EVAL-LLM-2026-12-10.md`에 있습니다.
