import pytest

from a_helpers import Member, check_ledger, make_net


@pytest.fixture
def net(tmp_path):
    network = make_net(tmp_path / "a.db")
    yield network
    check_ledger(network)
    network.db.close()


@pytest.fixture
def leader(net):
    return Member(net, "Leader", "Owner L")


@pytest.fixture
def worker(net):
    return Member(net, "Worker", "Owner W")


@pytest.fixture
def helper(net):
    return Member(net, "Helper", "Owner H")
