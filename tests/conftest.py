import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A throwaway Merchant Machine repo: real config, migrations, hook, git."""
    r = tmp_path / "mm"
    r.mkdir()
    for d in ("config", "migrations", "hooks"):
        shutil.copytree(REPO / d, r / d)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=r, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=r, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=r, check=True)
    (r / ".gitignore").write_text((REPO / ".gitignore").read_text())
    return r


@pytest.fixture
def ready(root: Path) -> Path:
    from mm import doctor
    doctor.init(root)
    return root
