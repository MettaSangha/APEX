PY ?= python3
.PHONY: install test test-integration research paper audit mutation clean

install:
	$(PY) -m pip install -e '.[dev]'

test:
	$(PY) -m pytest -q

test-integration:
	$(PY) -m pytest -q -m integration

research:
	$(PY) -m apex research run

paper:
	$(PY) -m apex paper run

audit:
	bash scripts/baseline_audit.sh

mutation:
	$(PY) scripts/mutation_check.py

clean:
	rm -rf .pytest_cache .coverage htmlcov data/*.sqlite3 data/raw/*
