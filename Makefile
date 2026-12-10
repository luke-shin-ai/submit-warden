# Submit Warden
#
#   make test        the whole suite, no API key needed
#   make eval        the 30 notice label set, baseline against the rebuilt core
#   make eval-agent  the same, through the Deep Agents graph with a scripted model
#   make eval-llm    the same, through a real model (needs a free model key)
#   make demo        the ten fixtures, replay only, no key
#
# The core loop is rebuilt on deepagents. The baseline it is measured against
# is frozen in `src/submit_warden/baseline.py` and is never improved.

PY ?= python3
export PYTHONPATH := src

EVAL_DIR ?= eval/results

.PHONY: all test eval eval-agent eval-llm eval-replay labels demo doctor privacy clean

all: test eval

test:
	$(PY) -m pytest -q

eval:
	@# The label set is the scoring source of truth. Refuse to score a broken one.
	$(PY) scripts/verify_labels.py
	$(PY) -m submit_warden.evaluate --judge policy --out $(EVAL_DIR)

eval-agent:
	@# Same rules, but every verdict runs through the real graph and its checkpointer.
	$(PY) -m submit_warden.evaluate --judge graph --out $(EVAL_DIR)

eval-llm:
	@# Needs SUBMIT_WARDEN_MODEL and its key (groq, nim, google_genai, ollama).
	$(PY) -m submit_warden.evaluate --judge llm --out $(EVAL_DIR)

eval-replay:
	@# Answers from eval/replay-cache, recorded from real model runs.
	$(PY) -m submit_warden.evaluate --judge replay --out $(EVAL_DIR)

labels:
	$(PY) scripts/build_labels.py
	$(PY) scripts/verify_labels.py

demo:
	$(PY) -m submit_warden demo

doctor:
	$(PY) -m submit_warden doctor

privacy:
	@# 저장소 옆 .private-terms.txt 의 문자열이 트리와 이력에 남았는지 검사한다.
	$(PY) scripts/scan_private_terms.py --history

clean:
	rm -rf runs/eval .pytest_cache
	find . -name '__pycache__' -type d -prune -exec rm -rf {} +
