# [core] 재구현: 판단을 에이전트로 옮긴 기록 (2026-12-10)

범위: `src/submit_warden/core.py`, `judge.py`, `conflicts.py`, `tools.py`, `agent.py`, `state_machine.py`, `models.py`, `diff_engine.py`, `baseline.py`, `evaluate.py`, `Makefile`
기준 문서: `hackathons/langchain-korea-2026/BOUNDARY-AND-PERSONA-2026-12-09.md` 개정 1
평가셋: `eval/labels.csv` 30건 (확정: `eval/LABEL-FINALIZATION-2026-12-10.md`)

## 1. 왜 고쳤나

대회 전 배선은 판단을 모델 밖에서 끝냈다. `load_and_diff`가 차이를 계산하고 `decide_state`가 행동을 정했으며, 모델은 그 답을 문장으로 옮겨 적었다. 확정판 2절은 이 구조를 "판단 기능 폐기"로 분류하고, 핵심 판단을 `deepagents` 위로 재구현하라고 정했다. 운영진 회신(2026-12-07 17:57)도 "핵심 기능은 반드시 deepagents로"라고 못 박았다.

그래서 이번 변경의 중심은 하나다. **판단 도구를 없애고, 판단을 에이전트에게 돌려준다.** 사실 추출은 코드에 남기고, 안전 경계는 게이트로 지키고, 판단만 에이전트가 한다.

## 2. 도구: 4종 읽기 + 게이트된 행동

| 도구 | 입력 | 돌려주는 것 | 성격 |
| --- | --- | --- | --- |
| `read_notice` | 대회 ID, 공지 URL | 제목, 마감, 게시 시각, 원문 해시, 자격, 필수 항목, 심사 기준, 본문, 마감 대조, 모순 목록 | 읽기 |
| `read_prior_state` | 대회 ID | 직전 스냅샷, 필드별 차이(이전 값, 새 값), 증거 해시, 열린 승인 | 읽기 |
| `read_submission_status` | 대회 ID | 제출 여부, 횟수, 마지막 제출 시각, 제출 탭 개설 여부, 열린 승인 | 읽기 |
| `read_user_preferences` | 없음 | 목표(대상/참가), 알림 창 시간, 지금 시각, 마감까지 남은 시간, 창 안 여부 | 읽기 |
| `record_judgment` | action, reason, quotes, unverified, recheck_at | 수락 또는 거절과 그 사유 | 판단 기록 |
| `propose_action` | kind, summary, 승인 증거 해시 | 승인 대기, 승인 뒤 실행 결과 | 사람 승인 |
| `withdraw_action` | 행동 id, 사유 | 철회 결과 | 코드 |
| `write_artifact` | 종류 목록 | 쓴 파일 | 근거 게이트 |
| `scan_repo_emails` | git log 출력 | 금지 도메인 적발 | 코드 |

`decide_state`는 없앴다. 판단 어휘는 일곱 개(`act`, `silent`, `defer`, `hold`, `reject`, `cancel`, `invalidate`)이고, 에이전트는 그중 하나를 사유와 인용과 함께 기록한다.

## 3. 판단 규칙은 한 벌, 쓰는 곳은 둘

`judge.py`에 규칙을 한 번 적었고 두 곳이 같은 것을 쓴다.

- `agent.py`의 시스템 프롬프트: 모델이 읽는 규칙
- `judge.judge()`: 키가 없을 때 같은 규칙을 코드로 실행하는 결정론 판단

두 벌을 따로 적으면 반드시 갈라진다. `make eval --judge graph`는 실제 그래프에 스크립트 모델을 넣어 두 경로가 같은 답을 내는지 확인한다(`tests/test_eval_graph.py`).

규칙 순서는 확정판 3절 표를 그대로 옮겼다. 중복, 무변경, 모순, 자격 차단, 승인 무효화, 제출 형식, 마감 창, 심사 기준(목표 축), 자격 완화, 본문/홍보/숫자. 자세한 표는 README의 "판단 규칙" 절에 있다.

## 4. 모순을 읽는 네 가지 모양 (`conflicts.py`)

확정판 3절의 "같은 필드에 두 공식 출처가 다른 값: 보류"를 마감 날짜 밖으로넓혔다. 기존 `crosscheck_deadline`은 마감만 봤다.

| 모양 | 무엇을 잡나 | 라벨 사례 |
| --- | --- | --- |
| `deadline` | 마크업 값과 본문 문장이 다른 날짜 | (픽스처 08) |
| `limit_value` | 같은 대상의 용량, 개수 상한이 두 번 다르게 적힘. GiB와 GB를 바이트로 환산해 비교 | KW-06 (ZIP 32GiB 대 20GB) |
| `weight` | 한 줄은 동일 가중, 다른 줄은 항목별 배점 | RL-02 |
| `eligibility_polarity` | 한 자격 줄은 배제, 다른 줄은 환영 | RL-03 |
| `field_negation` | 필수 항목 한 줄이 다른 필수 항목을 부정어와 함께 언급 | CG-04 |

오탐은 보류를 잘못 띄우는 비용이라 규칙을 좁게 썼다. 30건 전수에서 이 네 모양만 걸리고 나머지 26건은 0건이다(`tests/test_conflicts.py`가 양방향으로 고정한다).

## 5. 게이트: 거절은 하되 대신 고르지 않는다

`core.check_judgment`가 거절하는 것.

1. 공지에 모순이 있는데 `act`
2. 자격이 참가를 막는 방향인데 `act`
3. 바뀐 필드도 충돌도 없는데 `act`, `hold`, `invalidate`
4. 철회할 승인이 없는데 `invalidate`
5. 보류 근거(모순, 자격 차단, 확인 불가)가 없는데 `hold`
6. 인용문이 원문에 없는데 인용을 붙임
7. 판단 사유가 비었거나 어휘가 일곱 개 밖

`write_artifacts`는 판단 기록과 근거 필드가 없으면 `PermissionError`로 막는다. 산출물은 근거가 있어야 열린다.

## 6. 승인 흐름을 SQLite 체크포인터에 연결

| 대회 전 | 이번 |
| --- | --- |
| `PriorState.open_actions`에 열린 승인을 담아 다음 이벤트로 넘김 | `actions` 테이블에서 읽는다 |
| `InMemorySaver` | `langgraph.checkpoint.sqlite.SqliteSaver` |
| 무효화 규칙이 `state_machine.decide()` 안에 | `state_machine.invalidate_open_actions()`로 분리, `core.apply_judgment()`가 호출 |

승인 대기 상태와 행동 기록이 같은 `state.sqlite`에 있다. 그래서 앞선 프로세스가 남긴 승인을 다음 프로세스가 철회할 수 있다. `tests/test_core_flow.py::test_an_approval_raised_in_one_process_is_withdrawn_in_the_next`가 그 장면을 두 세션으로 나눠 검증하고, `approval_invalidated` 사건에 묶인 해시와 지금 해시를 함께 남긴다.

`pyproject.toml`에 `langgraph-checkpoint-sqlite`를 더했다(무료, MIT).

## 7. 심사 기준 필드

`Notice`에 `judging_criteria`를 더했고, `to_dict()`가 이 필드를 포함하므로 스냅샷 해시에도 들어간다. `PriorState`에도 같은 필드를 두어 차이를 계산한다. `diff_engine.diff_notice(..., include_judging=False)`는 대회 전 비교를 재현하는 스위치이고, 기준선만 그 값을 쓴다.

기준선 해시는 `baseline.legacy_notice_hash()`가 필드를 빼고 계산한다. 필드를 더했다고 중복 판정이 깨지면 비교 자체가 성립하지 않기 때문이다.

## 8. 평가 하네스 (`make eval`)

```
make eval        judge.py 규칙으로 두 경로 채점 (키 불필요, 기본)
make eval-agent  실제 그래프 + 스크립트 모델
make eval-llm    실제 무료 모델 (키 필요)
make eval-replay 실제 모델 기록 재생
```

두 경로는 같은 하네스를 쓴다. 라벨 행을 읽고, 사례 입력을 세우고, 경로를 돌리고, 마지막에 라벨과 비교한다. 기대값은 실행이 끝난 뒤 다른 파일에서 읽으므로 어느 경로에도 새어 들어가지 않는다.

## 9. 실측값 (2026-12-10, `make eval`)

| 지표 | 기준선 | 신규 [core] |
| --- | --- | --- |
| 7어휘 정답률 | 24/30 (80.0%) | 30/30 (100.0%) |
| 상태 일치율 | 24/30 (80.0%) | 30/30 (100.0%) |
| 행동 10 | 8/10 | 10/10 |
| 침묵 12 | 12/12 | 12/12 |
| 보류 5 | 1/5 | 5/5 |
| 승인 3 | 3/3 | 3/3 |

기준선 오답 6건.

| id | 기대 | 기준선 | 왜 |
| --- | --- | --- | --- |
| KW-01 | act | silent | 심사 기준 필드가 없어 변경이 보이지 않음 |
| KW-03 | act | silent | 같음 |
| RL-02 | hold | silent | 같음 |
| KW-06 | hold | act | 용량 상한 충돌을 읽지 못함 |
| CG-04 | hold | act | 두 요건 동시 불가를 읽지 못함 |
| RL-03 | hold | act | 자격 두 줄의 극성 충돌을 읽지 못함 |

## 10. 이 수치를 읽는 법

`policy`와 `graph` 두 방식으로 같은 30/30이 나왔다. 두 방식 모두 판단 규칙이 `judge.py` 한 곳에서 나오므로, 이 30/30은 **"구현이 자기가 지키기로 한 규칙을 지켰다"**는 뜻이다.

실제 모델 수치는 그 뒤에 쟀다. NVIDIA NIM 무료 `nvidia/nemotron-3.5-lightning-30b-a3b`로 `make eval-llm`을 돌려 30/30, 모델 호출 105회, 토큰 913,662, 판단 1,554초를 얻었고, 그 판단 30건을 `eval/replay-cache/`에 기록해 키 없이 `make eval-replay`로 30/30을 재생한다. 이 실측에서 드러난 결함(사용자 목표와 알림 창을 볼 수 없던 것, 규칙 문장 순서가 채점 코드와 달랐던 것)을 고친 기록은 `EVAL-LLM-2026-12-10.md`에 있다.

기준선과 갈리는 6건이 이번 재구현의 값이다. 그 6건은 모두 "필드가 없다" 또는 "모순을 읽지 못한다"에서 나왔고, 규칙을 외운 결과가 아니다.

## 11. 남은 일

1. ~~무료 모델 키를 넣고 `make eval-llm`으로 실제 모델 수치를 낸다.~~ 완료(2026-12-10, NVIDIA NIM 무료 모델로 30/30, 기록은 `eval/replay-cache/`, 경위는 `EVAL-LLM-2026-12-10.md`). Groq 무료 등급은 하루 20만 토큰 한도 때문에 30건을 채울 수 없어 제공자를 바꿨다.
2. 모순 규칙의 오탐을 라벨 30건 밖에서 재본다. 지금은 30건 안에서만 0건이다.
3. 설명서 6쪽에 넣을 비교표는 이 문서 9절과 `eval/results/`의 표를 그대로 쓴다.
4. 커밋은 `[core]`와 `[infra]`로 나눠 남겼다. 푸시는 하지 않았다.
