PYTHON ?= python

.PHONY: demo test lint format typecheck coverage mutation eval docs

demo:
	$(PYTHON) tools/repro_demo.py

test:
	$(PYTHON) -m pytest

lint:
	ruff check src tools tests
	ruff format --check src tools tests

format:
	ruff format src tools tests

typecheck:
	mypy src

coverage:
	$(PYTHON) -m pytest --cov=uvil --cov-report=term-missing --cov-report=xml

mutation:
	$(PYTHON) tools/mutation_check.py --write-report

eval:
	$(PYTHON) tools/eval_external.py --update-docs

docs:
	mkdocs build --strict
