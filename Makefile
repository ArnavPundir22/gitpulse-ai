PYTHON ?= python3
PYTHONPATH := src

.PHONY: install test test-unit test-integration lint verify serve sandbox clean

install:
	$(PYTHON) -m pip install -e . --no-build-isolation

test:
	PYTHONPATH=$(PYTHONPATH) $(PYTHON) -W error::ResourceWarning -m unittest discover -s tests -v

test-unit:
	PYTHONPATH=$(PYTHONPATH) $(PYTHON) -W error::ResourceWarning -m unittest discover -s tests/unit -v

test-integration:
	PYTHONPATH=$(PYTHONPATH) $(PYTHON) -W error::ResourceWarning -m unittest discover -s tests/integration -v

lint:
	$(PYTHON) -m py_compile $$(find src tests -name '*.py')
	bash -n run.sh scripts/verify.sh

verify:
	./scripts/verify.sh

serve:
	./run.sh

sandbox:
	PYTHONPATH=$(PYTHONPATH) $(PYTHON) -m gitpulse sandbox --scenario $${SCENARIO:-clean}

clean:
	rm -rf build dist .pytest_cache .sandbox demo_repo .gitpulse-report.json
	find . -type d -name '__pycache__' -exec rm -rf {} +
