#!/usr/bin/env python3
"""Package gitpro's VS Code extension a second time, as yantrakar.llmpro, next to gitpro's VSIX.

    python3 scripts/llmpro_vsix.py DIST    # after versions.py --stamp and gitpro's `vsce package --out DIST`

llmpro is gitpro under another name (llmpro/pypi on PyPI), and so is its extension: the same code and
version, with llmpro's name, display name and README (llmpro/vscode/README.md). vscode/package.json and
vscode/README.md are changed only while vsce runs, and are put back after. The new VSIX is then compared
with gitpro's: the same files and version, and a package.json that differs only in the fields set here.
"""
from __future__ import annotations

import json
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VSCODE = ROOT / "vscode"
README = ROOT / "llmpro" / "vscode" / "README.md"
RENAMED = ("name", "displayName", "description", "keywords")


def manifest(gitpro: dict) -> dict:
    """gitpro's package.json with llmpro's name; nothing else changes."""
    out = dict(gitpro)
    out["name"] = out["displayName"] = "llmpro"
    out["description"] = "gitpro's extension under the llmpro name (install one of the two). " + gitpro["description"]
    out["keywords"] = [*gitpro["keywords"][:8], "llm", "agents"][:10]
    return out


def package(dist: Path) -> Path:
    """vsce takes no README from outside vscode/, so llmpro's README stands in for gitpro's while it runs."""
    files = {VSCODE / "package.json": None, VSCODE / "README.md": README.read_text(encoding="utf-8")}
    kept = {path: path.read_text(encoding="utf-8") for path in files}
    gitpro = json.loads(kept[VSCODE / "package.json"])
    files[VSCODE / "package.json"] = json.dumps(manifest(gitpro), indent=2, ensure_ascii=False) + "\n"
    out = dist / f"llmpro-{gitpro['version']}.vsix"
    try:
        for path, text in files.items():
            path.write_text(text, encoding="utf-8")
        subprocess.run(["npx", "vsce", "package", "--out", str(out)], cwd=VSCODE, check=True)
    finally:
        for path, text in kept.items():
            path.write_text(text, encoding="utf-8")
    return out


def check(llmpro: Path, gitpro: Path) -> None:
    """The llmpro VSIX holds gitpro's files, renamed and nothing more; AssertionError if not."""
    with zipfile.ZipFile(llmpro) as a, zipfile.ZipFile(gitpro) as b:
        assert set(a.namelist()) == set(b.namelist()), set(a.namelist()) ^ set(b.namelist())
        mine, theirs = (json.loads(z.read("extension/package.json")) for z in (a, b))
        for name in a.namelist():
            if name not in ("extension/package.json", "extension/readme.md", "extension.vsixmanifest"):
                assert a.read(name) == b.read(name), f"{name} differs from gitpro's"
        assert README.read_text(encoding="utf-8").encode() == a.read("extension/readme.md"), "not llmpro's README"
    assert mine["name"] == "llmpro" and mine["version"] == theirs["version"], (mine["name"], mine["version"])
    assert {k: v for k, v in mine.items() if k not in RENAMED} == \
        {k: v for k, v in theirs.items() if k not in RENAMED}, "package.json differs beyond the name"


def main(argv: list) -> int:
    if len(argv) != 1:
        print(__doc__.strip().splitlines()[2].strip(), file=sys.stderr)
        return 2
    dist = Path(argv[0]).resolve()
    out = package(dist)
    check(out, dist / out.name.replace("llmpro-", "gitpro-", 1))
    print(f"ok: {out.name} is gitpro's extension under the llmpro name")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
