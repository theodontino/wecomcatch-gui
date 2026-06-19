.PHONY: init doctor sync sync-status export status repair-time test clean-build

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

test:
	PYTHONPATH=src PYTHONPYCACHEPREFIX=build/pycache python3 -m unittest discover -s tests -v
	PYTHONPYCACHEPREFIX=build/pycache python3 -m compileall -q src

clean-build:
	rm -rf build
