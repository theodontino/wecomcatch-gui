.PHONY: init doctor sync sync-status export status repair-time gui gui-install \
        test clean-build lint format privacy ci-local fake-wecom-smoke release-check hooks precommit-run

RELEASE_RECORD ?= docs/release-evidence/0.8.0-beta.1.md
PROTOCOL_REPO ?= ../student-track-wcg-protocols
STUDENT_TRACK_REPO ?= ../student-track

PYTHON_TEST_BIN := $(if $(wildcard build/venv/bin/python),build/venv/bin/python,python3)
RUFF_BIN := $(if $(wildcard build/venv/bin/ruff),build/venv/bin/ruff,ruff)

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
	build/venv/bin/python -m pip install -e '.[app,test]'
	swift build --package-path macos

test:
	PYTHONPATH=src PYTHONPYCACHEPREFIX=build/pycache $(PYTHON_TEST_BIN) -m unittest discover -s tests -v
	PYTHONPYCACHEPREFIX=build/pycache $(PYTHON_TEST_BIN) -m compileall -q src

# --- Lint / format / privacy ----------------------------------------------------
# 单人 macOS 项目，统一在 Makefile 暴露入口，避免到处手敲命令。

lint:
	$(RUFF_BIN) check src scripts
	$(RUFF_BIN) format --check src scripts

format:
	$(RUFF_BIN) check --fix src scripts
	$(RUFF_BIN) format src scripts

privacy:
	python3 scripts/check_privacy.py --all

precommit-run:
	python3 -m pre_commit run --all-files

hooks:
	./scripts/install_hooks.sh

# --- 本地复现 CI ---------------------------------------------------------------
# 等价于 .github/workflows/ci.yml 的轻量核心闸门：
#   ruff / Python tests / privacy 与 SwiftUI build。

ci-local: lint test privacy
	swift build --package-path macos
	@echo
	@echo "ci-local: Python 与 SwiftUI 核心闸门通过。"

fake-wecom-smoke:
	PYTHON_BIN=$(PYTHON_TEST_BIN) tests/fixtures/fake_wecom/run_smoke.sh

release-check: ci-local
	swift test --package-path macos
	$(MAKE) fake-wecom-smoke
	./macos/scripts/build_app.sh
	$(PYTHON_TEST_BIN) scripts/smoke_packaged_app.py build/wcg-app/WCGApp.app
	test -f "$(PROTOCOL_REPO)/scripts/protocol_tool.py"
	python3 "$(PROTOCOL_REPO)/scripts/protocol_tool.py" check --student-track "$(STUDENT_TRACK_REPO)" --wcg .
	python3 "$(PROTOCOL_REPO)/scripts/protocol_tool.py" conformance --student-track "$(STUDENT_TRACK_REPO)" --wcg .
	$(PYTHON_TEST_BIN) scripts/check_release_record.py "$(RELEASE_RECORD)" \
		--project-root . \
		--app build/wcg-app/WCGApp.app \
		--student-track "$(STUDENT_TRACK_REPO)" \
		--protocol-repo "$(PROTOCOL_REPO)"
	@echo "release-check: 自动门禁与版本对应的证据口径均通过。"

clean-build:
	rm -rf build
