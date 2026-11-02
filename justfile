# Justfile for common development tasks

# List available commands
default:
    @just --list

# Build COSMOS gem plugin (requires Ruby and rake)
# If no VERSION is provided, pulls from pyproject.toml
build-gem VERSION="":
    #!/usr/bin/env bash
    if ! command -v rake &> /dev/null; then
        echo "Error: rake not found. Please install Ruby and rake first."
        exit 1
    fi
    VERSION="{{VERSION}}"
    if [ -z "$VERSION" ]; then
        VERSION=$(grep '^version' pyproject.toml | head -1 | sed 's/.*"\(.*\)"/\1/')
    fi
    echo "Building COSMOS gem plugin version $VERSION..."
    rake build VERSION=$VERSION
    echo "Gem built successfully!"
    ls -lh *.gem 2>/dev/null || echo "No gem file found"
    # The newest gem is the one just built: rake rewrites prerelease versions, so its name can't be predicted
    GEM=$(ls -t *.gem 2>/dev/null | head -1)
    if [ -n "$GEM" ]; then
        if command -v sha256sum &> /dev/null; then
            sha256sum "$GEM" | tee "$GEM.sha256"
        else
            shasum -a 256 "$GEM" | tee "$GEM.sha256"
        fi
    fi

# Build COSMOS gem with auto-generated dev version (timestamp)
# Pulls base version from pyproject.toml
build-gem-dev:
    #!/usr/bin/env bash
    if ! command -v rake &> /dev/null; then
        echo "Error: rake not found. Please install Ruby and rake first."
        exit 1
    fi
    BASE_VERSION=$(grep '^version' pyproject.toml | head -1 | sed 's/.*"\(.*\)"/\1/')
    VERSION="${BASE_VERSION}-dev.$(date +%Y%m%d%H%M%S)"
    echo "Building COSMOS gem plugin version $VERSION..."
    rake build VERSION=$VERSION
    echo "Development gem built successfully!"
    ls -lh *.gem 2>/dev/null || echo "No gem file found"

# Install python dependencies
install:
    uv sync

# Install python with dev dependencies
install-dev:
    uv sync --dev

# Run all python tests
test:
    uv run --group dev pytest tests/ -v

# Run python tests with coverage
test-cov:
    uv run --group dev coverage run -m pytest tests/ -v
    uv run --group dev coverage report -m

# Run python tests in watch mode
test-watch:
    uv run --group dev pytest-watch tests/

# Run specific python test file
test-file FILE:
    uv run --group dev pytest {{FILE}} -v

# Check python code with ruff
lint:
    uv run --group dev ruff check .

# Fix python linting issues automatically
lint-fix:
    uv run --group dev ruff check --fix .

# Format python code with ruff
format:
    uv run --group dev ruff format .

# Check python formatting without making changes
format-check:
    uv run --group dev ruff format --check .

# Run all python checks (lint + format check + typecheck + tests)
check: lint format-check typecheck test

# Build the python package
build:
    uv build

# Clean python build artifacts
clean:
    rm -rf dist/
    rm -rf build/
    rm -rf *.egg-info
    rm -rf .pytest_cache
    rm -rf .ruff_cache
    find . -type d -name __pycache__ -exec rm -rf {} +
    find . -type f -name "*.pyc" -delete

# Update python dependencies
update:
    uv lock --upgrade

# Show python project info
info:
    @echo "Project: openc3-cosmos-maritime-events"
    @echo "Python version:"
    @uv run python --version
    @echo "\nInstalled packages:"
    @uv pip list

# Run Python REPL with package loaded
repl:
    uv run python

# Type check python with ty
typecheck:
    uv run --group dev ty check --exit-zero-on-warning lib/ tests/

# Generate python test coverage report in HTML
coverage-html:
    uv run --group dev coverage run -m pytest tests/
    uv run --group dev coverage html
    @echo "Coverage report generated in htmlcov/index.html"

# Clean gem artifacts
clean-gem:
    rm -f *.gem
    @echo "Gem files cleaned"

# Full python clean (Python + Gem)
clean-all: clean clean-gem

# Export python project dependencies to requirements.txt (runtime only)
export-requirements:
    uv export --no-dev --no-hashes --no-emit-project -o requirements.txt
    @echo "Runtime requirements exported to requirements.txt"

# Export all python dependencies including dev to requirements-dev.txt
export-requirements-dev:
    uv export --no-hashes --no-emit-project -o requirements-dev.txt
    @echo "All requirements (including dev) exported to requirements-dev.txt"