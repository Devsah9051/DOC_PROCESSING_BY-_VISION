# EGCA Git-Pull Validation & Compatibility Gate
# Cross-platform targets. Locally on Windows use .\validate.ps1 (or -Fast).
PYTHON ?= python

.PHONY: validate validate-fast preflight lint unit integration build compat report clean

validate: ## Full gate: Preflight -> Lint -> Unit -> Integration -> Build -> Compat -> Report
	$(PYTHON) scripts/validate/run_all.py

validate-fast: ## Fast gate: skips Integration + Build (no Docker/Node needed)
	$(PYTHON) scripts/validate/run_all.py --fast

preflight:
	$(PYTHON) scripts/validate/preflight.py

lint:
	$(PYTHON) scripts/validate/run_lint.py

unit:
	$(PYTHON) scripts/validate/run_unit.py

integration:
	$(PYTHON) scripts/validate/run_integration.py

build:
	$(PYTHON) scripts/validate/run_build.py

compat:
	$(PYTHON) scripts/validate/run_compat.py

report:
	$(PYTHON) scripts/validate/report.py

clean:
	rm -rf .validate