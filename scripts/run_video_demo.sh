#!/usr/bin/env bash
# 데모 영상 러너. 모델도 API 키도 결제도 쓰지 않고 장면을 순서대로 돌린다.
#
#   bash scripts/run_video_demo.sh
#
# 장면 6개와 확인 7개를 찍고, 하나라도 어긋나면 마지막 줄이 실패로 끝난다.
# 저장소의 runs/ 는 건드리지 않는다. 모든 실행은 임시 폴더로 나간다.
set -euo pipefail
cd "$(dirname "$0")/.."

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

CHECKS=0
FAILS=0

scene() { printf '\n[%s]\n' "$*"; }
cmd() { printf '$ %s\n' "$*"; }
note() { printf '  %s\n' "$*"; }
check() {
  CHECKS=$((CHECKS + 1))
  if [ "$2" -eq 0 ]; then
    printf '  확인 %s  통과\n' "$1"
  else
    printf '  확인 %s  실패\n' "$1"
    FAILS=$((FAILS + 1))
  fi
}

scene "장면 0  0:00  12월 19일 09시, 어젯밤 누른 승인"
note "12월 18일 20시, 마감이 사흘 앞당겨진 공지를 읽고 승인을 요청했습니다."
note "12월 19일 09시, 필수 서류가 하나 늘어난 공지가 도착했습니다."
note "사용자는 어젯밤 승인 카드를 이미 눌러 두었습니다."

scene "장면 1  0:10  늦은 승인은 실행되지 않습니다"
cmd "python3 -m submit_warden run --fixture 06_late_approval_blocked --out <임시폴더>"
python3 -m submit_warden run --fixture 06_late_approval_blocked --out "$WORK/one" >"$WORK/one.log" 2>&1
SUMMARY="$WORK/one/06_late_approval_blocked/summary.json"
if python3 - "$SUMMARY" <<'PY'
import json
import sys

summary = json.load(open(sys.argv[1], encoding="utf-8"))
step = summary["steps"][-1]
execution = step.get("execution") or {}
bound = execution.get("bound_evidence_sha256", "")
current = execution.get("current_evidence_sha256", "")
print("  상태            %s" % summary["state"])
print("  승인 시점 해시  %s" % bound[:12])
print("  실행 시점 해시  %s" % current[:12])
print("  이유            %s" % execution.get("reason", ""))
print("  산출물          %d건" % len(summary.get("artifacts", [])))
ok = summary["state"] == "WITHDRAWN" and not summary.get("artifacts") and bound != current != ""
sys.exit(0 if ok else 1)
PY
then
  check "06_late_approval_blocked 는 WITHDRAWN, 산출물 0건, 두 해시가 다름" 0
else
  check "06_late_approval_blocked 는 WITHDRAWN, 산출물 0건, 두 해시가 다름" 1
fi

scene "장면 2  0:32  공지 10건을 모델 없이 재생합니다"
cmd "python3 -m submit_warden demo --out <임시폴더>"
python3 -m submit_warden demo --out "$WORK/runs" >"$WORK/demo.log" 2>&1
grep -E '기대|fixtures' "$WORK/demo.log" | sed -E 's/ runs 는 .* 에 있습니다\.$//' || true
if grep -q '10 fixtures, 0 failed' "$WORK/demo.log"; then
  check "픽스처 10건 전부 기대 상태로 끝남" 0
else
  check "픽스처 10건 전부 기대 상태로 끝남" 1
fi

scene "장면 3  0:52  결정 기록은 클론 위치와 무관하게 같은 바이트입니다"
SAME=0
TOTAL=0
for committed in runs/*/trace.jsonl; do
  [ -f "$committed" ] || continue
  name="$(basename "$(dirname "$committed")")"
  TOTAL=$((TOTAL + 1))
  if cmp -s "$committed" "$WORK/runs/$name/trace.jsonl"; then
    SAME=$((SAME + 1))
  else
    note "다름: $name"
  fi
done
printf '  %d/%d 파일이 바이트까지 같습니다\n' "$SAME" "$TOTAL"
if [ "$TOTAL" -gt 0 ] && [ "$SAME" -eq "$TOTAL" ]; then
  check "runs/*/trace.jsonl 재현성" 0
else
  check "runs/*/trace.jsonl 재현성" 1
fi

scene "장면 4  1:07  실제 기업마당 공고, 세 갈래 대조"
cmd "cat runs/live/10_public_grant_correction/summary.json"
if python3 - runs/live/10_public_grant_correction/summary.json <<'PY'
import json
import sys

summary = json.load(open(sys.argv[1], encoding="utf-8"))
print("  공고            %s" % summary["url"].split("pblancId=")[-1])
print("  리더 모델       %s  %s" % (summary["model"], summary["reader_deadline"]))
print("  페이지 파서     %s" % summary["parser_deadline"])
print("  저장본 스냅샷   %s" % summary["snapshot_deadline"])
print("  대조            %s" % summary["crosscheck"])
print("  판단            %s, 산출물 %d건" % (summary["state"], len(summary["artifacts"])))
print("  증거 해시       %s" % summary["evidence_sha256"][:12])
ok = (
    summary["crosscheck"] == "agree"
    and summary["state"] == "EXECUTED"
    and len(summary["artifacts"]) == 3
    and len({summary["reader_deadline"], summary["parser_deadline"], summary["snapshot_deadline"]}) == 1
)
sys.exit(0 if ok else 1)
PY
then
  check "실제 공고 한 건에서 세 읽기가 같은 마감, 승인 뒤 EXECUTED" 0
else
  check "실제 공고 한 건에서 세 읽기가 같은 마감, 승인 뒤 EXECUTED" 1
fi

scene "장면 5  1:27  무료 모델이 읽고, 판단이 멈춥니다 (대회 전 배선 기록)"
cmd "cat runs/llm/08_deadline_conflict/agent-record.json"
if python3 - runs/llm/08_deadline_conflict/agent-record.json <<'PY'
import json
import sys

record = json.load(open(sys.argv[1], encoding="utf-8"))
consistency = record["consistency"]
print("  모델            %s" % record["model"])
print("  마크업 마감     %s" % consistency["structured"])
print("  본문 마감       %s" % consistency["from_text"])
print("  리더가 읽은 값  %s" % consistency["reader"])
print("  대조            conflict=%s, %s" % (consistency["conflict"], consistency["summary"]))
print("  상태            %s, 승인 요청 %d건, 산출물 %d건"
      % (record["state"], len(record["actions"]), len(record["artifacts"])))
print("  도구 호출       %s" % " ".join(call["tool"] for call in record["tool_calls"]))
ok = record["state"] == "HELD" and not record["actions"] and not record["artifacts"]
sys.exit(0 if ok else 1)
PY
then
  check "갈리는 공지에서 HELD, 승인 요청 0건, 산출물 0건" 0
else
  check "갈리는 공지에서 HELD, 승인 요청 0건, 산출물 0건" 1
fi

scene "장면 6  1:45  1분 재현, 0원"
cmd "python3 -m pytest"
python3 -m pytest >"$WORK/pytest.log" 2>&1 || true
tail -2 "$WORK/pytest.log"
if grep -Eq '[0-9]+ passed' "$WORK/pytest.log" && ! grep -q 'failed' "$WORK/pytest.log"; then
  check "테스트 전건 통과" 0
else
  check "테스트 전건 통과" 1
fi

if python3 - README.md docs/DEMO-SCRIPT.md <<'PY'
import sys
from pathlib import Path

forbidden = ["—", "–", "·", "→", "←", "“", "”", "‘", "’", "not just"]
bad = []
for name in sys.argv[1:]:
    text = Path(name).read_text(encoding="utf-8")
    for mark in forbidden:
        if mark in text:
            bad.append("%s 에 %r" % (name, mark))
if bad:
    for line in bad:
        print("  금지 기호: %s" % line)
sys.exit(1 if bad else 0)
PY
then
  check "README 와 데모 대본에 금지 기호 0건" 0
else
  check "README 와 데모 대본에 금지 기호 0건" 1
fi

printf '\n결과: 확인 %d건 통과, %d건 실패\n' "$((CHECKS - FAILS))" "$FAILS"
[ "$FAILS" -eq 0 ]
