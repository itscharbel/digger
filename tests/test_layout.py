"""The dependency rules in CLAUDE.md, checked from the import statements."""

import ast
from pathlib import Path

ROOT = Path(__file__).parent.parent / "digger"
_IO = {"sqlite3", "fastapi", "click", "rich", "requests", "spotipy", "mutagen", "os", "pathlib"}


def _imports(package: str):
    for path in (ROOT / package).rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                yield from ((path, a.name) for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if base == "digger":
                    yield from ((path, f"digger.{a.name}") for a in node.names)
                else:
                    yield path, base


def _packages(name: str) -> str:
    return name.split(".")[1] if name.startswith("digger.") else ""


def test_pure_packages_do_no_io():
    for package in ("domain", "text", "matching"):
        for path, name in _imports(package):
            # domain names files by Path, which is a value, not I/O
            if package == "domain" and name == "pathlib":
                continue
            assert name.split(".")[0] not in _IO, f"{path} imports {name}"


def test_nothing_below_services_looks_up():
    for package in ("domain", "text", "matching", "sources", "acquire", "analysis",
                    "export", "storage"):
        for path, name in _imports(package):
            assert _packages(name) not in {"services", "cli", "web"}, f"{path} imports {name}"


def test_cli_and_web_go_through_services():
    for package in ("cli", "web"):
        for path, name in _imports(package):
            if name.startswith("digger."):
                allowed = {"services", "domain", "config", "jobs", "cli", "web"}
                assert _packages(name) in allowed, f"{path} imports {name}"


def test_sql_lives_in_storage():
    for path, name in _imports("."):
        if name == "sqlite3":
            assert path.parent.name == "storage", path


def test_services_never_print():
    for path, name in _imports("services"):
        assert name.split(".")[0] not in {"rich", "click", "tqdm"}, f"{path} imports {name}"


def test_web_files_stay_small():
    for path in (ROOT / "web").rglob("*.py"):
        assert len(path.read_text().splitlines()) <= 200, path
