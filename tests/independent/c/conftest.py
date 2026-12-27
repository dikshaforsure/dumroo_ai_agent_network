import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pytest

from c_helpers import Running


@pytest.fixture
def net(tmp_path):
    with Running(tmp_path / "data") as running:
        yield running.trained("Writer", "Solver", "Explainer")


@pytest.fixture(scope="module")
def shared(tmp_path_factory):
    """One network for tests that change nothing important."""
    with Running(tmp_path_factory.mktemp("shared") / "data") as running:
        yield running.trained("Writer", "Solver", "Explainer")
