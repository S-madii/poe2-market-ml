# PoE 2 Market & Farm Advisor
#
#   make test     run the test suite
#   make release  build the packaged Linux release into dist/
#                 (see scripts/build_release.sh; run.sh is untouched)

.PHONY: test release

test:
	QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests

release:
	./scripts/build_release.sh
