import os
import subprocess
import sys
from pathlib import Path


def _open_database(cwd, env):
    subprocess.run(
        [
            sys.executable,
            "-c",
            "from app.db.store import connect; connect().close()",
        ],
        cwd=cwd,
        env=env,
        check=True,
    )


def test_connect_uses_database_path_environment_variable(tmp_path):
    db_path = tmp_path / "volume" / "dellivery.db"
    db_path.parent.mkdir()
    env = {**os.environ, "DATABASE_PATH": str(db_path)}

    _open_database(Path(__file__).resolve().parents[1], env)

    assert db_path.is_file()


def test_connect_uses_railway_volume_mount_when_database_path_is_unset(tmp_path):
    volume_path = tmp_path / "railway-volume"
    volume_path.mkdir()
    env = {**os.environ, "RAILWAY_VOLUME_MOUNT_PATH": str(volume_path)}
    env.pop("DATABASE_PATH", None)

    _open_database(Path(__file__).resolve().parents[1], env)

    db_path = volume_path / "dellivery.db"
    assert db_path.is_file()
