# Aegis — quick commands. Run `make` for help.
PY      := .venv/bin/python
PIP     := .venv/bin/pip
PORT    ?= 8765
URL     := http://127.0.0.1:$(PORT)

.DEFAULT_GOAL := help

.PHONY: help up start dev stop install clean test sse status open

help:
	@echo "Aegis — available commands:"
	@echo ""
	@echo "  make up         Start the server + open browser (foreground)"
	@echo "  make dev        Same, but with auto-reload on code changes"
	@echo "  make start      Start in the background (use 'make stop' to kill)"
	@echo "  make stop       Kill any aegis process on port $(PORT)"
	@echo "  make install    Set up .venv + install dependencies"
	@echo "  make status     Curl /api/status"
	@echo "  make sse        Stream SSE events from a demo case for 25 seconds"
	@echo "  make open       Open $(URL) in browser"
	@echo "  make clean      Wipe data/cases/, uploads/, *.png screenshots"
	@echo ""

up:
	@./run.sh --port $(PORT)

dev:
	@./run.sh --port $(PORT) --reload

start:
	@./run.sh --port $(PORT) --no-browser > .aegis.log 2>&1 &
	@sleep 2
	@echo "Aegis running in background. Logs → .aegis.log"
	@echo "Open: $(URL)"

stop:
	@lsof -ti :$(PORT) 2>/dev/null | xargs -r kill -9 || true
	@echo "Stopped."

install:
	@test -d .venv || python3 -m venv .venv
	@$(PIP) install --quiet --upgrade pip
	@$(PIP) install -r requirements.txt
	@test -f .env || cp .env.example .env
	@echo "Installed. Edit .env to add API keys."

status:
	@curl -s $(URL)/api/status | python3 -m json.tool

sse:
	@CID=$$(curl -s $(URL)/api/cases | python3 -c "import sys,json;cs=json.load(sys.stdin);print(next((c['id'] for c in cs if c.get('borrower')=='Sarah Mehta'), cs[0]['id'] if cs else ''))"); \
	if [ -z "$$CID" ]; then echo "No cases yet — visit $(URL) and click a demo card first."; exit 1; fi; \
	echo "Streaming $$CID for 25s..."; \
	curl -s --max-time 25 -N $(URL)/api/case/$$CID/stream | grep "^event:" | sort | uniq -c

open:
	@open $(URL) || xdg-open $(URL) || echo "Open $(URL) manually"

clean:
	@rm -rf data/cases data/reports data/alerts.json data/graph.json
	@rm -f uploads/*.pdf uploads/*.docx uploads/*.txt 2>/dev/null || true
	@rm -f *.png
	@echo "Cleaned. Restart server to regenerate prewarmed demo cases."
