"""Release consistency: invariants V1 to V3.

V1  Every place that declares the release version agrees with contour.__version__:
    pyproject.toml, server.json (server and PyPI package), CITATION.cff and the
    shipped consultation run file (which pins the engine version, CR1).
V2  CHANGELOG.md has a heading for the current version.
V3  CHANGELOG.md ships in the source distribution (MANIFEST.in).
"""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from contour import __version__


class Versions(unittest.TestCase):
    def test_V1_every_declared_version_agrees(self):
        server = json.loads((ROOT / 'server.json').read_text())
        run_file = json.loads((ROOT / 'configs' / 'consultation-franklin-vt-example.json').read_text())
        found = {
            'pyproject.toml': re.search(r'^version = "([^"]+)"', (ROOT / 'pyproject.toml').read_text(), re.M).group(1),
            'server.json': server['version'],
            'server.json packages[0]': server['packages'][0]['version'],
            'CITATION.cff': re.search(r'^version: (\S+)', (ROOT / 'CITATION.cff').read_text(), re.M).group(1),
            'consultation run file': run_file['engine']['version'],
        }
        self.assertEqual({k: v for k, v in found.items() if v != __version__}, {})

    def test_V2_changelog_has_current_version(self):
        text = (ROOT / 'CHANGELOG.md').read_text()
        self.assertRegex(text, rf'(?m)^## {re.escape(__version__)}\b')

    def test_V3_changelog_ships_in_sdist(self):
        self.assertIn('CHANGELOG.md', (ROOT / 'MANIFEST.in').read_text().split())


if __name__ == '__main__':
    unittest.main()
