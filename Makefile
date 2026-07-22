.PHONY: init doctor sync sync-status export status repair-time gui gui-install test clean-build

PYTHON_TEST_BIN := $(if $(wildcard build/venv/bin/python),build/venv/bin/python,python3)

init:
	./bin/wecomcatch init

doctor:
	./bin/wecomcatch doctor

sync:
	./bin/wecomcatch sync-start

sync-status:
	./bin/wecomcatch sync-status

export:
	./bin/wecomcatch export

status:
	./bin/wecomcatch status

repair-time:
	./bin/wecomcatch repair-time

gui:
	./bin/wecomcatch gui

gui-install:
	python3 -m venv build/venv
	build/venv/bin/python -m pip install --upgrade pip
	build/venv/bin/python -m pip install -e '.[test]'
	cd web && npm install && npm run build

test:
	PYTHONPATH=src PYTHONPYCACHEPREFIX=build/pycache $(PYTHON_TEST_BIN) -m unittest discover -s tests -v
	PYTHONPYCACHEPREFIX=build/pycache $(PYTHON_TEST_BIN) -m compileall -q src

clean-build:
	rm -rf build
