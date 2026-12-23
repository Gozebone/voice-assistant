.PHONY: test bridge-test lint compile clean

PYTHON ?= python3
PYTEST ?= pytest

test:
	$(PYTEST) -q

bridge-test:
	PYTHONPATH=services/ha-bridge $(PYTEST) -q services/ha-bridge/tests tests

lint:
	ruff check --select F821,F401 services tests integrations

compile:
	$(PYTHON) -m py_compile services/ha-bridge/app/*.py services/assistant-mcp/app.py services/assistant-mcp/assistant_mcp/*.py \
		services/research-mcp/app.py services/research-mcp/research_mcp/*.py \
		services/presentation-mcp/app.py services/presentation-mcp/presentation_mcp/*.py \
		services/tts-normalizer/app/*.py integrations/horizon-print/*.py tests/*.py
	$(PYTHON) -m compileall -q services integrations tests
	sh -n integrations/horizon-print/run.sh

clean:
	find . -type d \( -name __pycache__ -o -name .pytest_cache \) -prune -exec rm -rf {} +
