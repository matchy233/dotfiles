---
name: python
description: Default Python conventions for tooling (uv, ruff, pixi), type annotations, string formatting, project config, and The Zen of Python. Use when writing Python code in any project. Existing project conventions always take priority over these defaults.
---

# Python Project Conventions

Always honor existing project conventions first; apply these defaults only where the project has none.

- **Style & types**: follow PEP 20 (explicit, flat, no bare `except:`); annotate all parameters and return types using Python 3.11+ built-in generics (`list`, `dict`, `X | None`); use f-strings only (never `%` or `.format()`).
- **Tooling**: use `ruff` (`line-length = 88`, rules `E, F, I, UP, B, SIM`), `uv` for Python versions and packages (never raw `pip install` or `setup.py`), and `pixi` for conda-forge/bioconda dependencies (never conda/mamba; commit `pixi.toml` and `pixi.lock`; isolate conflicting tools in named environments).
- **Layout split (no `src/` in either)**:
  - **Scripting / data analysis**: no package and no `[build-system]`; put standalone `argparse` + `if __name__ == "__main__":` scripts under `scripts/`, tool config in `ruff.toml`/`pytest.ini` or `[tool.*]`-only `pyproject.toml`.
  - **Installable / importable software**: flat layout with `package_name/` directly at repo root, `pyproject.toml` (`hatchling`), `tests/`, and `.python-version`.
