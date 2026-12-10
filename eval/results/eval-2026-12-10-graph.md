# make eval 결과 (2026-12-10 09:04)

라벨 30건, 판단 방식 `graph`.

실제 deepagents 그래프를 돌리고 모델 자리에 스크립트 모델을 넣었습니다. 판단 규칙은 policy 와 같으므로 두 실행의 수치는 같아야 합니다.

## 1. 전체

| 지표 | 기준선 (pre-contest) | 신규 [core] | 차이 |
| --- | --- | --- | --- |
| 7어휘 정답률 | 80.0% (24/30) | 100.0% (30/30) | +6건 |
| 상태 일치율 | 80.0% (24/30) | 100.0% (30/30) | +6건 |
| 4분류 정답률 | 80.0% (24/30) | 100.0% (30/30) | +6건 |

## 2. 4분류별 정답률

| 분류 | 건수 | 기준선 | 신규 [core] |
| --- | --- | --- | --- |
| act | 10 | 8/10 | 10/10 |
| silent | 12 | 12/12 | 12/12 |
| hold | 5 | 1/5 | 5/5 |
| approval | 3 | 3/3 | 3/3 |

## 3. 한 줄 주장에 들어갈 실측값

| 항목 | 값 |
| --- | --- |
| 침묵해야 할 변경 12건 중 침묵 | 12건 |
| 근거가 불확실한 5건 중 보류(예약 보류 포함) | 5건 |
| 승인 뒤 원문이 바뀐 1건 중 승인 무효화 | 1건 |

## 4. 오답

### 기준선 (6건)

| id | 바뀐 필드 | 기대 | 실제 | 사유 |
| --- | --- | --- | --- | --- |
| KW-01 | judging_criteria | act/PROPOSED | silent/SILENT | 본문 문장만 바뀌었고 판단 대상 필드는 그대로입니다. |
| KW-03 | judging_criteria | act/PROPOSED | silent/SILENT | 본문 문장만 바뀌었고 판단 대상 필드는 그대로입니다. |
| KW-06 | required_field | hold/HELD | act/PROPOSED | 필수 제출 항목이 늘었습니다. |
| CG-04 | required_field | hold/HELD | act/PROPOSED | 필수 제출 항목이 늘었습니다. |
| RL-02 | judging_criteria | hold/HELD | silent/SILENT | 본문 문장만 바뀌었고 판단 대상 필드는 그대로입니다. |
| RL-03 | eligibility | hold/HELD | act/PROPOSED | 자격 조항이 바뀌었습니다. 다만 참가를 막는 문장은 아니라 확인 요청으로 올립니다. |

### 신규 [core] (0건)

오답 없음.

## 5. 사례별

| id | 프로필 | 기대 | 기준선 | 신규 [core] |
| --- | --- | --- | --- | --- |
| LC-01 | A | act | act | act |
| LC-02 | A | act | act | act |
| LC-03 | A | silent | silent | silent |
| LC-04 | B | silent | silent | silent |
| LC-05 | B | defer | defer | defer |
| LC-06 | A | invalidate | invalidate | invalidate |
| KW-01 | A | act | silent | act |
| KW-02 | A | act | act | act |
| KW-03 | A | act | silent | act |
| KW-04 | C | silent | silent | silent |
| KW-05 | C | silent | silent | silent |
| KW-06 | A | hold | act | hold |
| KW-07 | C | reject | reject | reject |
| SC-01 | C | act | act | act |
| SC-02 | C | silent | silent | silent |
| SC-03 | C | silent | silent | silent |
| SC-04 | C | cancel | cancel | cancel |
| QNX-01 | A | act | act | act |
| QNX-02 | A | act | act | act |
| QNX-03 | B | silent | silent | silent |
| QNX-04 | A | silent | silent | silent |
| CG-01 | A | act | act | act |
| CG-02 | B | silent | silent | silent |
| CG-03 | B | silent | silent | silent |
| CG-04 | A | hold | act | hold |
| RL-01 | A | act | act | act |
| RL-02 | A | hold | silent | hold |
| RL-03 | A | hold | act | hold |
| RL-04 | B | silent | silent | silent |
| KI-01 | C | silent | silent | silent |

