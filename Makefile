PYTHON ?= python3
SPECIFY ?= .venv/bin/specify
export NODE ?= fios-core
PREVIEW_AGENT := local.fios.preview-telemetry

.PHONY: check test workspace-test post-training-test campaign-art-test campaign-art-acceptance campaign-art-preview-acceptance code-review-test code-review-acceptance research-test research-acceptance search-test search-acceptance projects-test operations-test operations-acceptance enrollment-test enrollment-acceptance scheduling-test scheduling-acceptance chat-test chat-acceptance pair-test pair-acceptance moe-test moe-acceptance spec-tools spec-check sample agent dashboard dashboard-stop
check: spec-check test
	docker compose config --quiet

test:
	PYTHONPATH=src $(PYTHON) -B -m unittest discover -s tests -v

campaign-art-test:
	PYTHONPATH=src $(PYTHON) -B -m unittest discover -s tests -p 'test_art_*.py' -v
	PYTHONPATH=src $(PYTHON) -B -m unittest discover -s tests -p test_image_profiles.py -v
	PYTHONPATH=src $(PYTHON) -B -m unittest discover -s tests -p test_chat_web.py -k campaign_art -v
	PYTHONPATH=src $(PYTHON) -B -m unittest discover -s tests -p test_chat_studio.py -k art_ -v

campaign-art-acceptance: campaign-art-test campaign-art-preview-acceptance

campaign-art-preview-acceptance:
	PYTHONPATH=src $(PYTHON) -B tests/macos/verify_art_handout.py
	$(PYTHON) -B tests/macos/verify_art_browser.py --orbstack

code-review-test:
	PYTHONPATH=src $(PYTHON) -B -m unittest discover -s tests -p 'test_code_*.py' -v
	PYTHONPATH=src $(PYTHON) -B -m unittest discover -s tests -p test_chat_studio.py -k 'defensive_review' -v
	PYTHONPATH=src $(PYTHON) -B -m unittest discover -s tests -p test_chat_studio.py -k 'sandbox_project' -v

code-review-acceptance:
	$(PYTHON) -B tests/macos/verify_code_browser.py --orbstack

research-test:
	PYTHONPATH=src $(PYTHON) -B -m unittest discover -s tests -p "test_research*.py" -v

research-acceptance:
	PYTHONPATH=src $(PYTHON) -B tests/macos/verify_research_reader.py
	PYTHONPATH=src $(PYTHON) -B tests/macos/verify_research_browser.py --orbstack

search-test:
	PYTHONPATH=src $(PYTHON) -B -m unittest discover -s tests -p "test_web_search*.py" -v

search-acceptance:
	$(PYTHON) -B tests/macos/verify_web_search.py

workspace-test:
	$(PYTHON) -c "from playwright.sync_api import sync_playwright"
	PYTHONPATH=src:tests $(PYTHON) -B -m unittest test_workspace_scenarios -v

post-training-test:
	PYTHONPATH=src:tests $(PYTHON) -B -m unittest test_post_training test_art_iteration -v

projects-test:
	PYTHONPATH=src $(PYTHON) -B -m unittest discover -s tests -p "test_project*.py" -v

operations-test:
	PYTHONPATH=src $(PYTHON) -B -m unittest discover -s tests -p 'test_operations*.py' -v

operations-acceptance:
	PYTHONPATH=src:tests $(PYTHON) -B tests/macos/verify_operations.py

enrollment-test:
	PYTHONPATH=src $(PYTHON) -B -m unittest discover -s tests -p 'test_*enrollment*.py' -v

enrollment-acceptance:
	PYTHONPATH=src:tests $(PYTHON) -B tests/macos/verify_enrollment.py

scheduling-test:
	PYTHONPATH=src $(PYTHON) -B -m unittest discover -s tests -p 'test_job*.py' -v

scheduling-acceptance:
	PYTHONPATH=src:tests $(PYTHON) -B tests/macos/verify_scheduling.py

chat-test:
	PYTHONPATH=src $(PYTHON) -B -m unittest discover -s tests -p "test_chat*.py" -v
	PYTHONPATH=src $(PYTHON) -B -m unittest discover -s tests -p "test_mini_inference.py" -v
	PYTHONPATH=src $(PYTHON) -B -m unittest discover -s tests -p "test_model_catalog.py" -v

chat-acceptance:
	PYTHONPATH=src:tests $(PYTHON) -B tests/macos/verify_chat.py

pair-test:
	PYTHONPATH=src:tests $(PYTHON) -B -m unittest test_pair_trials test_jaccl_transport test_chat_studio -v

moe-test:
	PYTHONPATH=src:tests $(PYTHON) -B -m unittest test_large_moe -v

moe-acceptance: pair-acceptance chat-acceptance
	$(PYTHON) -B tests/macos/verify_moe_webkit.py

pair-acceptance:
	PYTHONPATH=src:tests $(PYTHON) -B tests/macos/verify_pair.py

spec-tools:
	$(PYTHON) -m venv .venv
	.venv/bin/python -m pip --isolated install --index-url https://pypi.org/simple --only-binary=:all: --require-hashes -r .specify/requirements-macos-arm64-py315.txt
	.venv/bin/python -m pip check
	@if [ ! -f .specify/feature.json ]; then \
		SPECIFY_FEATURE_DIRECTORY=specs/001-platform-foundation bash .specify/scripts/bash/check-prerequisites.sh --require-spec --require-tasks; \
	fi

spec-check:
	$(SPECIFY) integration status
	SPECIFY_FEATURE_NO_PERSIST=1 bash .specify/scripts/bash/check-prerequisites.sh --json --require-spec --require-tasks --include-tasks

sample:
	PYTHONPATH=src $(PYTHON) -B -m backend.host_agent --node fios-core

agent:
	PYTHONPATH=src $(PYTHON) -B -m backend.host_agent --node "$$NODE" --watch

dashboard: sample
	docker --context orbstack compose up --build --detach --wait --wait-timeout 60
	@if ! launchctl list "$(PREVIEW_AGENT)" >/dev/null 2>&1; then \
		launchctl submit -l "$(PREVIEW_AGENT)" -e "$(CURDIR)/.fios/telemetry.log" -- \
			/usr/bin/env "PYTHONPATH=$(CURDIR)/src" "$(shell command -v $(PYTHON))" -B \
			-m backend.host_agent --node fios-core --watch --directory "$(CURDIR)/.fios/observations"; \
	fi

dashboard-stop:
	docker --context orbstack compose down
	@if launchctl list "$(PREVIEW_AGENT)" >/dev/null 2>&1; then launchctl remove "$(PREVIEW_AGENT)"; fi
