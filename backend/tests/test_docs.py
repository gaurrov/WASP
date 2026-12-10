"""The written docs must match the code they describe.

Runs against the repository checkout (`../docs`). The backend container doesn't mount `docs/`,
so these checks skip there; CI runs them for real.
"""

import re
from pathlib import Path

import pytest

from app import docs
from app.main import app

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
DEMO_CLI = Path(__file__).resolve().parents[1] / "app" / "demo" / "__main__.py"

pytestmark = pytest.mark.skipif(not DOCS.is_dir(), reason="docs/ is not in this checkout")

# PLAN.md is a historical build plan: it names paths and endpoints as they were, so it is exempt.
CURRENT_DOCS = [ROOT / "README.md", *sorted(p for p in DOCS.glob("*.md") if p.name != "PLAN.md")]
# Named in the docs as configuration locations; they exist only on a developer's machine.
OPTIONAL_PATHS = {"backend/.env"}


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _normalise(path: str) -> str:
    return re.sub(r"\{[^}]*\}", "{}", path)


def test_rules_register_is_current():
    assert _read(DOCS / "RULES.md") == docs.render(), (
        "regenerate with: docker compose exec -T backend python -m app.docs > docs/RULES.md"
    )


def test_api_paths_named_in_docs_exist():
    known = {_normalise(path) for path in app.openapi()["paths"]}
    named = {
        _normalise(token.split("?")[0])
        for doc in CURRENT_DOCS
        for token in re.findall(r"`(/api/[^`\s]*)`", _read(doc))
    }
    assert named, "no /api paths found in the docs; the pattern is probably wrong"
    # `/api/rules/*` is shorthand for a group: it passes if some route starts with the prefix.
    groups = {path[:-2] for path in named if path.endswith("/*")}
    exact = named - {path for path in named if path.endswith("/*")}
    assert sorted(exact - known) == []
    assert sorted(g for g in groups if not any(k.startswith(g + "/") for k in known)) == []


def test_repo_paths_named_in_docs_exist():
    missing = []
    for doc in CURRENT_DOCS:
        for token in re.findall(
            r"`((?:backend|frontend|docs|infra|\.github)/[\w./-]+)`", _read(doc)
        ):
            if token not in OPTIONAL_PATHS and not (ROOT / token).exists():
                missing.append(f"{doc.name}: {token}")
    assert missing == []


def test_demo_commands_and_flags_named_in_docs_exist():
    source = _read(DEMO_CLI)
    commands = set(re.findall(r'add_parser\("(\w+)"\)', source))
    flags = set(re.findall(r'add_argument\("(--[\w-]+)"', source))
    problems = []
    for doc in CURRENT_DOCS:
        for command, tail in re.findall(r"app\.demo\s+(\w+)([^`\n]*)", _read(doc)):
            if command not in commands:
                problems.append(f"{doc.name}: unknown command {command}")
            problems += [
                f"{doc.name}: {command} has no flag {flag}"
                for flag in re.findall(r"--[\w-]+", tail)
                if flag not in flags
            ]
    assert problems == []
