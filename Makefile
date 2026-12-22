.PHONY: test bridge-test compile clean

PYTHON ?= python3
PYTEST ?= pytest

test:
	$(PYTEST) -q

bridge-test:
	PYTHONPATH=services/ha-bridge $(PYTEST) -q services/ha-bridge/tests tests

compile:
	$(PYTHON) -m py_compile services/ha-bridge/app/*.py services/assistant-mcp/app.py \
		services/tts-normalizer/app/*.py integrations/horizon-print/*.py tests/*.py
	$(PYTHON) -m compileall -q services integrations tests
	sh -n integrations/horizon-print/run.sh

clean:
	find . -type d \( -name __pycache__ -o -name .pytest_cache \) -prune -exec rm -rf {} +
