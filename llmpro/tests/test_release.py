"""The release: the version in one file and releasepro.toml (spec 21). Reads files only."""
import re
import tomllib
from pathlib import Path

import llmpro

ROOT = Path(__file__).resolve().parent.parent
VERSION_FILE = ROOT / 'src' / 'llmpro' / 'VERSION'


def version():
    return VERSION_FILE.read_text().splitlines()[0].split()[0]


def test_the_version_file():
    first = VERSION_FILE.read_text().splitlines()[0]
    assert re.fullmatch(r'\d+\.\d+\.\d+  \d{4}-\d{2}-\d{2}  \S.*', first), first
    assert llmpro.__version__ == version()


def test_the_version_is_written_once():
    v = re.escape(version())
    files = [ROOT.parent / 'pyproject.toml', ROOT / 'releasepro.toml', *(ROOT / '.claude-plugin').iterdir(),
             ROOT.parent / '.claude-plugin' / 'marketplace.json',
             *(p for p in (ROOT / 'src').rglob('*') if p.is_file() and p != VERSION_FILE
               and '__pycache__' not in p.parts)]
    assert [p for p in files if re.search(rf'(?<![\d.]){v}(?![\d.])', p.read_text(errors='replace'))] == []


def test_pyproject_reads_the_version_file():
    """llmpro ships inside the gitpro package (0.5.0): the package version is gitpro's, llmpro's is its own."""
    hatch = tomllib.loads((ROOT.parent / 'pyproject.toml').read_text())['tool']['hatch']['version']
    assert hatch['path'] == 'src/gitpro/VERSION'
    assert re.match(hatch['pattern'], VERSION_FILE.read_text())['version'] == version()


def test_releasepro_toml():
    """llmpro ships inside gitpro (0.5.0); gitpro's release publishes it. This file serves `notes --check`."""
    cfg = tomllib.loads((ROOT / 'releasepro.toml').read_text())
    assert cfg['release'] == {'repo': 'sandeepshelke/gitpro', 'version_file': 'src/llmpro/VERSION',
                              'tag': 'llmpro-v{v}'}
    assert 'channel' not in cfg
    assert cfg['notes']['changelog'] == 'CHANGELOG.md' and cfg['notes']['summary']


def test_no_workflows_of_its_own():
    """GitHub runs only the repo root's .github/workflows; gitpro's release.yml releases llmpro."""
    assert not (ROOT / '.github').exists()


def test_the_changelog_has_the_version():
    assert re.search(rf'^## {re.escape(version())} \(\d{{4}}-\d{{2}}-\d{{2}}\)$',
                     (ROOT / 'CHANGELOG.md').read_text(), re.M)
