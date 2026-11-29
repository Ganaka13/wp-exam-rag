.PHONY: install test lint seed serve clean-index

install:
	uv sync --extra dev --extra pdf

test:
	uv run pytest -q

lint:
	uv run ruff check src tests evaluation scripts

seed:
	uv run python scripts/dev_seed.py --laws HGB --limit 1

serve:
	uv run python -m wpxr serve

verify-sources:
	uv run python scripts/verify_sources.py --network

clean-index:
	rm -f data/index/vectors.npz data/index/vectors.tmp.npz
