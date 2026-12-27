"""Folder browsing for picking library and download directories."""

from __future__ import annotations

from pathlib import Path


def listing(path: str, files: bool = False) -> dict:
    p = Path(path).expanduser().resolve()
    if not p.is_dir():
        p = p.parent
    dirs: list[str] = []
    file_list: list[str] = []
    try:
        for item in sorted(p.iterdir(), key=lambda x: x.name.lower()):
            if item.name.startswith("."):
                continue
            if item.is_dir():
                dirs.append(str(item))
            elif files and item.is_file():
                file_list.append(str(item))
    except PermissionError:
        pass
    parent = str(p.parent) if p != p.parent else None
    return {"path": str(p), "parent": parent, "dirs": dirs, "files": file_list}


def make_folder(parent: str, name: str) -> str:
    """Create one folder. Raises ValueError with a message for the user."""
    name = name.strip()
    if not name or "/" in name or "\\" in name:
        raise ValueError("Invalid folder name.")
    new_dir = Path(parent).expanduser().resolve() / name
    try:
        new_dir.mkdir(parents=False, exist_ok=False)
    except FileExistsError:
        raise ValueError("Folder already exists.") from None
    return str(new_dir)
