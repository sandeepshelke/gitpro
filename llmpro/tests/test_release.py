"""The release: llmpro ships in the gitpro package and has its version (0.5.1 on). Reads files only."""
import re
import tomllib
from pathlib import Path

import gitpro
import llmpro

ROOT = Path(__file__).resolve().parent.parent


def test_the_version_is_gitpros():
    assert llmpro.__version__ == gitpro.__version__
    assert re.fullmatch(r'\d+\.\d+\.\d+', llmpro.__version__)
    assert not (ROOT / 'src' / 'llmpro' / 'VERSION').exists() and not (ROOT / 'releasepro.toml').exists()


def test_the_version_is_written_once():
    v = re.escape(llmpro.__version__)
    files = [ROOT.parent / 'pyproject.toml', *(ROOT / '.claude-plugin').iterdir(), *(ROOT / 'pypi').iterdir(),
             ROOT.parent / '.claude-plugin' / 'marketplace.json',
             *(p for p in (ROOT / 'src').rglob('*') if p.is_file() and '__pycache__' not in p.parts)]
    assert [p for p in files if re.search(rf'(?<![\d.]){v}(?![\d.])', p.read_text(errors='replace'))] == []


def test_the_wheel_is_gitpros():
    hatch = tomllib.loads((ROOT.parent / 'pyproject.toml').read_text())['tool']['hatch']
    assert hatch['version']['path'] == 'src/gitpro/VERSION'
    assert 'llmpro/src/llmpro' in hatch['build']['targets']['wheel']['packages']


def test_no_workflows_of_its_own():
    """GitHub runs only the repo root's .github/workflows; gitpro's release.yml releases llmpro."""
    assert not (ROOT / '.github').exists()


def test_the_changelog_points_at_gitpros():
    text = (ROOT / 'CHANGELOG.md').read_text()
    assert 'Unreleased' not in text and "gitpro's CHANGELOG.md" in text.split('\n## ')[0]
