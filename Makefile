PY ?= python3

run:
	$(PY) main.py
test:
	$(PY) -m pytest -q tests
dmg:
	bash scripts/build_dmg.sh
