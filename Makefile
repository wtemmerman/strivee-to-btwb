.PHONY: adb-wifi schedule-install schedule-uninstall schedule-test install dev-install test test-cov test-watch benchmark-baseline benchmark lint format typecheck check start help setup-python

help:
	@echo "Available Commands"
	@echo ""
	@echo "Setup:"
	@echo "  make setup-python   - Ensure correct Python version is installed via uv"
	@echo "  make install        - Install production dependencies with uv"
	@echo "  make dev-install    - Install development and production dependencies with uv"
	@echo ""
	@echo "Weekly run:"
	@echo "  make adb-wifi           - Connect the phone over Wi-Fi (ADB_WIFI_HOST in .env)"
	@echo "  make schedule-test      - One dry run now, under launchd"
	@echo "  make schedule-install   - Run every Sunday 18:00 Montreal time (posts to BTWB)"
	@echo "  make schedule-uninstall - Remove the weekly run"
	@echo ""
	@echo "Development:"
	@echo "  make start          - Start the service locally"
	@echo "  make test           - Run tests"
	@echo "  make test-cov       - Run tests with coverage report"
	@echo "  make test-watch     - Run tests in watch mode (requires pytest-watch)"
	@echo ""
	@echo "Quality:"
	@echo "  make lint           - Run linting checks"
	@echo "  make format         - Format code"
	@echo "  make typecheck      - Run mypy static type checks"
	@echo "  make check          - Run lint + typecheck + tests (what CI runs)"
	@echo ""
	@echo "Cleaning:"
	@echo "  make clean          - Remove __pycache__ and .pyc files"
	@echo ""

setup-python:
	@command -v uv >/dev/null 2>&1 || { echo "uv is not installed. Please install it from https://docs.astral.sh/uv/"; exit 1; }
	uv python pin $(shell cat .python-version)
	uv python install

install: setup-python
	uv sync --all-extras

dev-install: setup-python
	uv sync --extra dev

adb-wifi:
	uv run strivee-btwb adb-wifi

schedule-test:
	uv run strivee-btwb schedule test

schedule-install:
	uv run strivee-btwb schedule install

schedule-uninstall:
	uv run strivee-btwb schedule uninstall

start:
	uv run strivee-btwb

test:
	uv run pytest tests/ -v

test-cov:
	uv run pytest tests/ --cov=strivee_btwb --cov-report=html --cov-report=term-missing
	@echo "Coverage report generated: htmlcov/index.html"

test-watch:
	uv run pytest-watch tests/ -- -v

# Accuracy + timing benchmark over saved captures (requires Ollama + captures/).
# Run baseline once to snapshot current model output, then compare after changes.
benchmark-baseline:
	uv run python -m tests.benchmark.run_baseline

benchmark:
	uv run python -m tests.benchmark.compare

lint:
	@echo "Running ruff lint..."
	uv run ruff check src tests

format:
	@echo "Formatting with ruff..."
	uv run ruff format src tests
	@echo "Organizing imports with ruff..."
	uv run ruff check --select I --fix src tests

typecheck:
	@echo "Running mypy..."
	uv run mypy

check: lint typecheck test
	@echo "All checks passed."

clean:
	find . -type d -name "__pycache__" -exec rm -r {} +
	find . -type f -name "*.pyc" -delete

.DEFAULT_GOAL := help
