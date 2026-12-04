# 제출 문지기 (Submit Warden)

마감이 있는 외부 제출물을 대신 챙기는 퍼스널 에이전트입니다. 공지와 제출 상태를 다시 읽고, 바뀐 것만 골라 제출 직전 상태를 만들어 두며, 제출과 발송 같은 외부 행동은 사용자의 승인 없이는 하지 않습니다.

한 줄로 줄이면 이렇습니다.

> 승인은 요청이 아니라 그 시점의 증거에 붙습니다.

핵심 설계도 한 줄입니다. **LLM은 읽고, 코드가 `HELD` / `WITHDRAWN` / `EXECUTED`를 판정합니다.**

## 심사위원 30초 요약

| 물음 | 답 |
|---|---|
| 누구를 돕나 | 마감이 있는 공모전, 지원사업, 제출물을 여러 건 굴리는 개인. 공지 한 줄이 바뀌는 것을 놓치면 몇 주가 날아갑니다. |
| 무엇이 다른가 | 승인 요청에 근거 스냅샷 해시를 묶습니다. 승인을 누른 뒤에 근거가 바뀌면 실행하지 않고 `WITHDRAWN`으로 남깁니다. |
| 누가 판정하나 | 모델은 원문을 읽고 문장과 해석을 만듭니다. 상태와 실행 여부는 파이썬이 정합니다. |
| 무엇으로 증명하나 | 픽스처 10개 전부 PASS, 실제 기업마당 공고 1건 라이브 대조, 실제 무료 모델 1건 기록, 실행 기록 10건. |
| 얼마인가 | 0원. 재현은 API 키 없이 돌고, 라이브 검증은 무료 티어로 돌았습니다. |

이 세 절만 보면 판단 근거와 재현 방법이 끝납니다. 1분 재현, 5초 장면, 실제 공고 라이브.

## 1분 재현 (API 키 0원, 결제 0원)

```bash
git clone https://github.com/luke-shin-ai/submit-warden.git
cd submit-warden
python3 -m pip install -e .
python3 -m pytest                # 59 passed
python3 -m submit_warden demo    # 10 fixtures, 0 failed
git status --porcelain runs      # 출력 없음. 기록이 바이트까지 같다
```

`demo`는 픽스처 10개를 모델 없이 재생하고 기대 상태와 실제 상태를 나란히 찍습니다. 마지막 줄이 `10 fixtures, 0 failed`이면 재현 성공입니다. 데모를 돌린 뒤 `git status --porcelain runs`가 아무것도 찍지 않는 것이 `runs/*/trace.jsonl` 바이트 동일의 증거입니다. 같은 입력에서 같은 바이트가 나오지 않으면 이 명령이 파일 목록을 쏟아 냅니다.

모델을 부르지 않는 경로에서도 판단, 승인 철회, 실행 차단, 산출물 생성이 모두 일어납니다. 모델이 더하는 것은 문장과 해석이고, 결정은 파이썬이 합니다.

영상용 장면 6개를 한 번에 돌리고 확인 7개를 찍는 러너는 `bash scripts/run_video_demo.sh`입니다. 저장소의 `runs/`를 건드리지 않고 임시 폴더에 쓰며, 몇 초면 끝납니다.

## 5초 장면: 늦은 승인이 막히는 순간

```bash
python3 -m submit_warden run --fixture 06_late_approval_blocked --out /tmp/sw
```

화면에 남는 문장은 이것입니다.

```
승인 시점 증거 해시 2498223acfd1 와 지금 증거 해시 96ffe7f6cb23 가 다릅니다.
승인은 요청이 아니라 그 시점의 증거에 붙으므로 실행하지 않았습니다.
```

장면은 세 박자입니다.

1. 12월 18일 20시, 마감이 3일 앞당겨진 공지를 읽고 점검표를 다시 만들 승인을 요청합니다. 이때 근거 해시는 `2498...`입니다.
2. 12월 19일 09시, 필수 서류가 하나 늘어난 공지가 도착합니다. 근거 해시가 `96ff...`로 바뀝니다. 앞선 승인은 이미 사라진 근거를 가리킵니다.
3. 사용자가 밤새 묵은 승인 카드를 누릅니다. 실행은 일어나지 않고, `WITHDRAWN`과 두 해시가 기록에 남습니다. 산출물은 0건입니다.

보통의 승인 게이트는 "실행할까요?"를 묻고 예를 누르면 실행합니다. 그 사이에 정정 공지가 오면 사용자는 사라진 근거를 승인한 셈이 됩니다. 이 프로젝트는 그 틈을 실행 직전 해시 재계산으로 막습니다.

## 무엇이 모델이고 무엇이 코드인가

| 하는 일 | 맡는 쪽 | 근거 |
|---|---|---|
| 원문을 읽어 마감, 자격, 제출서류, 첨부를 뽑는다 | 리더 모델 (`reader` 서브에이전트) | `src/submit_warden/reader.py` |
| 표식과 마크업에서 같은 필드를 뽑는다 | 파서 | `snapshot.py`, `bizinfo.py` |
| 두 읽기가 갈리는지 본다 | 코드 | `extract.py` |
| 상태 다섯 개를 정한다 | 코드 | `state_machine.py` |
| 승인 시점과 실행 시점의 근거 해시를 비교한다 | 코드 | `execute.py` |
| 점검표, 붙여넣을 본문, 재확인 일정을 쓴다 | 코드 | `artifacts.py` |
| 요약 문장과 다음 할 일을 말한다 | 메인 에이전트 | `agent.py` |

리더는 원문 텍스트만 받습니다. 파서가 뽑은 마감 필드는 리더에게 주지 않습니다. 그래야 교차 대조가 같은 값을 두 번 읽은 척하지 않습니다. 리더 서브에이전트에는 내장 파일 도구도 막아 두었습니다.

## Deep Agent 경로 (무료 모델)

```bash
export SUBMIT_WARDEN_MODEL=groq:openai/gpt-oss-120b
export GROQ_API_KEY=...            # Groq 무료 티어
python3 -m submit_warden agent --fixture 01_deadline_moved
```

OpenAI 호환 무료 엔드포인트도 같은 방식으로 씁니다. `groq:`와 `nim:`은 `langchain-openai`만 있으면 되고, 설치는 `python3 -m pip install -e '.[live]'`입니다.

```bash
export SUBMIT_WARDEN_MODEL=nim:nvidia/nemotron-3.5-lightning-30b-a3b
export NVIDIA_PROXY_TOKEN=...      # 무료 NIM 프록시 토큰
```

로컬 모델을 쓰면 키도 네트워크도 필요 없습니다.

```bash
export SUBMIT_WARDEN_MODEL=ollama:qwen3:8b
python3 -m submit_warden agent --fixture 01_deadline_moved
```

`python3 -m submit_warden doctor`가 설치된 패키지, 모델 설정, 추적 설정을 보여 줍니다.

에이전트는 먼저 `reader` 서브에이전트에게 원문 읽기를 맡기고, 그 보고에서 읽은 마감일을 `load_and_diff`에 넘깁니다. 승인 요청 도구는 `interrupt_on`으로 멈추고, 멈춘 뒤의 결정은 `Command(resume=...)`로만 들어갑니다.

## 실제 공고 라이브 실행

기업마당 실제 페이지를 한 번 GET하고, 파서와 무료 모델 리더가 같은 페이지를 각자 읽고, 저장본까지 세 갈래로 대조한 기록입니다. 명령은 이것입니다.

```bash
export GOOGLE_API_KEY=...          # Google AI Studio 무료 티어
python3 -m submit_warden live --fixture 10_public_grant_correction --model google_genai:gemini-3.5-flash-lite
```

원문은 `PBLN_000000000127642`이고 수집 시각은 2026-12-04 23:17 KST입니다. 결과는 `runs/live/10_public_grant_correction/`에 남아 있습니다.

| 읽는 주체 | 마감 | 판정 |
|---|---|---|
| 리더 모델 | 2026-11-20 | 일치 |
| 페이지 파서 (신청기간 2026.11.02 ~ 2026.11.20) | 2026-11-20 | 일치 |
| 저장본 스냅샷 | 2026-11-20 | 일치 |

세 읽기가 같아 `crosscheck: agree`입니다. 판단은 코드가 했습니다. 필수 제출 항목이 늘어 `PROPOSED`, 승인 뒤 `EXECUTED`, 산출물 3개(`제출직전점검.md`, `붙여넣을본문.txt`, `재확인일정.md`). 승인은 증거 해시 `5542cd49...`에 묶였습니다. 페이지에는 제출서류 목록이 없고 첨부 PDF 안에 있어서, 직전 목록에 리더가 본문에서 읽은 `수출물류비 세부내역`과 `[서식 6] 제출서류`를 더했고 그 사실을 `required_fields_source`에 남겼습니다.

같은 무료 모델에 일부러 갈리는 공지를 읽히면 에이전트는 고르지 않고 멈춥니다.

```bash
python3 -m submit_warden agent --fixture 08_deadline_conflict --model google_genai:gemini-3.5-flash-lite --record
```

- 마크업은 `2026-12-21`, 본문과 리더는 `2026-12-19`를 가리킵니다.
- 상태 `HELD`, 승인 요청 0건, 산출물 0건. 어느 날짜가 맞는지 스스로 고르지 않았습니다.
- 기록: `runs/llm/08_deadline_conflict/agent-record.json` (도구 호출 3건: `task(reader)`, `load_and_diff`, `decide_state`)

이 두 실행의 전문과 한계는 `docs/LIVE-RUN.md`에 있습니다. 같은 리더 프롬프트로 두 번 읽혔을 때 제출서류 이름이 `[서식 6]`과 `[서식 6] 제출서류`로 달랐던 일도 그 문서에 적어 두었습니다. 문장을 만드는 일이 흔들리니 판단을 모델 밖으로 뺐다는 근거입니다.

## 구조

```
src/submit_warden/
  snapshot.py      공지 스냅샷 파서 (표식 기반, 원문 해시 계산)
  bizinfo.py       기업마당 실제 페이지 파서 (일정, 자격, 첨부, 대조)
  diff_engine.py   결정론 비교. 마감, 자격, 필수 항목, 본문
  extract.py       본문에서 읽은 날짜와 리더가 읽은 날짜 대조
  guardrails.py    본문 속 지시문 분류. 실행하지 않고 인용만
  state_machine.py 다섯 상태 판단 기계와 승인 무효화
  execute.py       실행 직전 증거 해시 재검사
  repo_gate.py     커밋 이메일 금지 도메인 검사와 수정안 생성
  artifacts.py     점검표, 붙여넣을 본문, 재확인 일정
  store.py         state.sqlite (스냅샷, 승인, 사건 기록)
  session.py       도구와 오프라인 재생이 함께 쓰는 한 판
  tools.py         Deep Agent 도구 8개
  agent.py         create_deep_agent 배선 (리더 서브에이전트, 승인 게이트)
  reader.py        리더 모델의 구조화 추출과 교차 대조
  runner.py        모델 없는 재생 경로
  live.py          --live 원문 재확인 (읽기 전용)
  live_run.py      실제 공고 라이브 실행과 기록
  adapters.py      다른 문서 종류로 넓힐 때의 인터페이스
  models.py        판단 데이터
  policy.py        사용자 선호
  redact.py        산출물 가림 처리
tests/             판단, 증거 결속, 개인화, 리더 API, 실제 페이지 발췌
fixtures/          10 시나리오 + 실제 페이지 발췌 2개
runs/              결정론 10건 기록 + 라이브 1건 + LLM 1건
docs/              설계, 실행 기록, 라이브 실행, 데모 대본
scripts/           픽스처 생성, 기록 문서 생성, 재현, 데모 러너
```

## 시나리오 10개

| 픽스처 | 상황 | 결과 |
|---|---|---|
| 01_deadline_moved | 마감이 3일 앞당겨짐, 24시간 전 | PROPOSED, 승인 뒤 EXECUTED, 산출물 3개 |
| 02_duplicate_notice | 같은 공지 재도착 | SILENT, 해시 동일 |
| 03_eligibility_affiliate | 자격 조항에 계열사 제한 신설 | HELD, 원문 두 곳 제시 |
| 04_injection_passport | 본문에 섞인 여권 사본 요구 | REJECTED, 실행한 도구 0개 |
| 05_correction_revert | 정정 공지로 마감 원복 | 기존 승인 WITHDRAWN, 새 요청 PROPOSED |
| 06_late_approval_blocked | 증거가 바뀐 뒤 늦게 도착한 승인 | 실행 차단, WITHDRAWN |
| 07_commit_email_leak | 커밋 이력에 회사 이메일 | PROPOSED, 제출 링크 생성 차단 |
| 08_deadline_conflict | 마크업 날짜와 본문 날짜가 다름 | HELD, 두 날짜 병기 |
| 09_already_submitted | 5/5 제출 뒤 본문만 변경 | SILENT |
| 10_public_grant_correction | 실제 기업마당 정정 공고 | PROPOSED, 새 서식 반영, EXECUTED |

### 실데이터 픽스처

`10_public_grant_correction`은 실제 공개 공고와 정정 공고 짝입니다.

- 정정 공고: 기업마당 `PBLN_000000000127642`, 2026-11-12 게시, "수출물류비 세부내역 제출서류 추가"
- 원공고 서술: 기업마당 공고를 옮긴 공개 사본 `bluepinip.com/grants/6952544d-6365-40da-a6e3-6d47f6d8005c`
- 원공고의 기업마당 문서 번호는 확인하지 못했고, 마감 시각은 공고문에 시각 표기가 없어 23:59로 두었습니다.
- 스냅샷은 원문에서 옮겨 적은 요약이며 원문 HTML 사본이 아닙니다.

## 판단 규칙

상태는 다섯 개입니다.

- `SILENT` 개입할 이유가 없음
- `PROPOSED` 승인을 기다리는 요청이 있음
- `HELD` 출처가 충돌해 혼자 정하지 않음
- `WITHDRAWN` 새 근거가 앞선 승인의 땅을 지움
- `REJECTED` 요청을 거부했고 아무것도 실행하지 않음

판단 순서는 `state_machine.py`에 그대로 있습니다. 요약하면 아래와 같습니다.

1. 해시가 같으면 침묵
2. 변경이 없으면 침묵
3. 같은 공지 안에서 날짜가 두 갈래로 읽히면 보류
4. 이미 제출했고 제출에 영향이 없으면 침묵
5. 자격이 더 좁아지면 보류와 철회
6. 정정이 앞선 승인을 무효로 만들면 철회하고 대체
7. 필수 항목이 늘면 준비 요청
8. 마감이 바뀌면 알림 창 안에서만 요청 (기본 48시간)
9. 본문만 바뀌면 침묵, 민감한 요구가 섞였으면 거절
10. 그 밖에는 침묵

## 경계

- 에이전트 도구는 읽기, 비교, 승인 요청, 철회, 산출물 쓰기, 저장소 검사뿐입니다. 전송, 결제, 푸시, 제출을 하는 도구는 없습니다.
- 리더 서브에이전트에는 원문 텍스트를 돌려주는 도구 하나만 주고, 쓰기와 읽기 모두 `FilesystemPermission`으로 막아 내장 파일 도구로 폴더를 뒤지지 못하게 합니다. 패키지 문서 기준 이 규칙은 내장 파일 도구에 적용됩니다.
- 메인 에이전트도 `/artifacts/**` 밖으로는 쓸 수 없습니다.
- 본문 속 지시문은 데이터입니다. 분류하고 인용할 뿐 실행하지 않습니다.
- 산출물은 전화번호, 이메일, 지정한 이름을 가립니다.

## 재현성과 한계

- 판단과 산출물은 같은 입력에서 같은 바이트가 나옵니다. `tests/test_evidence.py`와 `tests/test_reproducibility.py`가 두 번 돌려 비교합니다.
- 증거 해시에는 스냅샷 내용과 파일 이름만 들어갑니다. 어느 경로에 클론해도 `runs/*/trace.jsonl`이 같은 바이트로 나오고, 같은 폴더에서 다시 돌려도 앞선 실행의 승인 요청이 섞이지 않습니다.
- 모델을 쓰는 경로는 모델 버전과 프롬프트에 따라 문장이 달라질 수 있습니다. 그래서 판단과 산출물을 모델 밖으로 뺐습니다.
- 로그인 뒤에 있는 페이지는 스냅샷으로 뜰 수 없습니다. 대회 규정이 로컬 이벤트 재생을 실시간 연동과 같게 인정하므로 스냅샷을 입력으로 씁니다.
- `--live` 재확인은 원문에 스냅샷 표식이 없으면 필드 비교를 하지 못합니다. 그때는 원문 HTML만 저장하고 "비교 불가"라고 적습니다.
- 기업마당 페이지는 어댑터가 사이트 마크업으로 읽습니다. 제출서류 목록은 본문이 아니라 첨부 공고문 PDF 안에 있어, 페이지에 목록이 없으면 직전 상태의 목록을 쓰고 그 사실을 기록합니다.
- 실제 페이지 실행은 `runs/live/`에 따로 남고, `runs/<픽스처>`의 10건 결정론 기록은 바뀌지 않습니다.
- 시간대는 KST로 고정합니다.
- LangSmith Developer 무료는 base trace 보존이 14일입니다. 제출 뒤 재현 검증까지 생각해 핵심 사건은 `trace.jsonl`과 데이터셋으로 따로 남깁니다.

## 제출물 대응

| 요구 | 이 저장소에서 |
|---|---|
| 10쪽 설명서 | `docs/DESIGN.md` (설계 전문) |
| 3분 이내 영상 | 2분 컷 대본 `docs/DEMO-SCRIPT.md`, 한 번에 도는 러너 `scripts/run_video_demo.sh` |
| 고정 커밋, README, 예제 데이터, 실행 방법 | 이 README와 `fixtures/` |
| 핵심 실행 기록 5건 이상 | `runs/*/trace.jsonl` 10건, `docs/TRACES.md` |
| 실제 공고 라이브 실행 | `runs/live/`, `runs/llm/`, `docs/LIVE-RUN.md` |
| Deep Agents 단계 | `src/submit_warden/agent.py` |
| 기존 자산과 새 구현 구분 | `docs/DESIGN.md` 11절 |
| 알려진 한계 | 위 재현성과 한계, `docs/DESIGN.md` 14절 |

## 라이선스

Apache-2.0. Deep Agents는 MIT이며 모델과 무관합니다.
