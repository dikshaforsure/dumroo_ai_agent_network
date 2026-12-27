import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "attacks")]

from common import TemporaryNetwork  # noqa: E402


@pytest.fixture
def net():
    with TemporaryNetwork() as network:
        yield network
