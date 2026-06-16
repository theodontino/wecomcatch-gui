.PHONY: init doctor inspect scan layout extract-current archive-current-history load-current-to-top classify-current-directions archive-one archive-all-bg archive-job-status export status test clean-build

init:
	./bin/wecomcatch init

doctor:
	./bin/wecomcatch doctor

inspect:
	./bin/wecomcatch inspect

scan:
	./bin/wecomcatch scan-sessions

layout:
	./bin/wecomcatch analyze-layout

extract-current:
	./bin/wecomcatch extract-current

archive-current-history:
	./bin/wecomcatch archive-current-history

load-current-to-top:
	./bin/wecomcatch load-current-to-top

classify-current-directions:
	./bin/wecomcatch classify-current-directions

archive-one:
	./bin/wecomcatch archive-pending --limit 1

archive-all-bg:
	./bin/wecomcatch archive-pending-bg --limit 0

archive-job-status:
	./bin/wecomcatch archive-job-status

export:
	./bin/wecomcatch refresh-time-context
	./bin/wecomcatch export-completed

plan-bootstrap:
	./bin/wecomcatch plan-bootstrap

status:
	./bin/wecomcatch status

test:
	PYTHONPATH=src PYTHONPYCACHEPREFIX=build/pycache python3 -m unittest discover -s tests -v
	PYTHONPYCACHEPREFIX=build/pycache python3 -m compileall -q src

clean-build:
	rm -rf build
