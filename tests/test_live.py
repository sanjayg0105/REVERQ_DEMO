import pytest
from demos import live, sweep

@pytest.mark.parametrize("fault,expected", [("reply_lost", ("completed", 1)), ("delayed", ("completed", 1)),
    ("dropped", ("completed", 1)), ("status_down", ("escalated", 0))], ids=["reply_lost", "delayed", "dropped", "status_down"])
def test_live(fault, expected): assert live.run(live.reverq, fault) == expected

def test_sweep(): assert sweep.sweep()[2] == 0
