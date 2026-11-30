from pathlib import Path

import pytest

from freeagent.cli import main

EXPECTED = {
    "website": ["index.html", "README.md"],
    "game": ["index.html", "README.md"],
    "telegram-bot": ["bot.py", "requirements.txt", "README.md"],
    "mobile-app": ["App.tsx", "package.json", "README.md"],
    "automation": ["scripts/job.py", ".github/workflows/scheduled.yml", "README.md"],
}


@pytest.mark.parametrize("kind,files", EXPECTED.items())
def test_scaffold_creates_expected_files(kind, files, tmp_path):
    dest = tmp_path / kind
    assert main(["scaffold", kind, str(dest)]) == 0
    for rel in files:
        assert (dest / rel).is_file(), f"{kind}: missing {rel}"
