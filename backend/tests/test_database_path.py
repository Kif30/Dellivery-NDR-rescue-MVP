import os
import subprocess
import sys
from pathlib import Path


def test_connect_uses_database_path_environment_variable(tmp_path):
    db_path = tmp_path / "volume" / "dellivery.db"
    db_path.parent.mkdir()
    env = {**os.environ, "DATABASE_PATH": str(db_path)}

    subprocess.run(
        [
            sys.executable,
            "-c",
            "from app.db.store import connect; connect().close()",
        ],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        check=True,
    )

    assert db_path.is_file()
