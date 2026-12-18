.DEFAULT_GOAL := help
UV ?= uv
DOCKER ?= docker
NPM ?= npm
LINUX_PYTHON_IMAGE ?= python:3.12-slim-bookworm

.PHONY: help sync test lint format check frontend build executable hooks pre-commit clean executable-linux executable-linux-x86_64

help:
	@printf '%s\n' \
	  'make sync        Install locked development dependencies' \
	  'make test        Run the test suite' \
	  'make lint        Check Python lint and formatting' \
	  'make format      Apply Python lint fixes and formatting' \
	  'make check       Run lint and tests' \
	  'make frontend    Install locked frontend dependencies and rebuild assets' \
	  'make build       Build Python wheel and source distribution' \
	  'make executable  Build dist/xeval (dist/xeval.exe on Windows)' \
	  'make executable-linux-x86_64  Build dist/linux-x86_64/xeval using Docker' \
	  'make hooks       Install pre-commit hooks' \
	  'make pre-commit  Check all tracked files with pre-commit' \
	  'make clean       Remove generated build/ and dist/ artifacts'

sync:
	$(UV) sync --frozen

test:
	$(UV) run --frozen pytest -q

lint:
	$(UV) run --frozen ruff check src tests
	$(UV) run --frozen ruff format --check src tests

format:
	$(UV) run --frozen ruff check --fix src tests
	$(UV) run --frozen ruff format src tests

check: lint test

frontend:
	$(NPM) --prefix frontend/report ci --ignore-scripts --no-audit --no-fund
	$(NPM) --prefix frontend/report run build

build: frontend
	$(UV) build

executable: frontend
	$(UV) run --frozen --group build pyinstaller --noconfirm --clean --onefile \
	  --name xeval --paths src --collect-submodules xeval --collect-data xeval \
	  --specpath build --workpath build/pyinstaller --distpath dist \
	  src/xeval/cli/__main__.py

executable-linux: executable-linux-x86_64

executable-linux-x86_64:
	$(DOCKER) buildx build --platform linux/amd64 --target export \
	  --build-arg PYTHON_IMAGE="$(LINUX_PYTHON_IMAGE)" \
	  --output type=local,dest=dist/linux-x86_64 \
	  --file packaging/Dockerfile.linux .

hooks: sync
	$(UV) run --frozen pre-commit install

pre-commit:
	$(UV) run --frozen pre-commit run --all-files

clean:
	rm -rf build dist
