PY ?= python3
.PHONY: install test test-integration research run doctor audit clean

install:
	$(PY) -m pip install -e '.[dev]'

test:
	$(PY) -m pytest -q

test-integration:
	$(PY) -m pytest -q -m integration

research:
	$(PY) -m apex research --synthetic --bars 1000

run:
	$(PY) -m apex run

doctor:
	$(PY) -m apex doctor

audit:
	bash scripts/baseline_audit.sh


clean:
	rm -rf .pytest_cache .coverage htmlcov data/*.sqlite3 data/raw/*
