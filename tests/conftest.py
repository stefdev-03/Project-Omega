"""Shared pytest fixtures: a temp config + SQLite DB and a FakeLXD."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from omega import config, store  # noqa: E402
from omega.lxd import FakeLXD  # noqa: E402


@pytest.fixture
def cfg(tmp_path):
    """The real config.yaml, with db_path and backup dir moved into tmp_path."""
    c = config.load()
    c["db_path"] = str(tmp_path / "omega.db")
    c["backup"]["dir"] = str(tmp_path / "backups")
    return c


@pytest.fixture
def db(cfg):
    """An initialised, empty event store. Returns the store module."""
    store.init_db(cfg["db_path"])
    return store


@pytest.fixture
def lxd():
    return FakeLXD()
