from core import generic as g
def run(i): return g.plan(*g.CASES[i][1:])
def test_generic_order(): assert "continue with courier-2" in run(0)["plans"]
def test_generic_travel(): assert "continue with hotel-2" in run(1)["plans"]
def test_reverse_dependency_undo(): assert run(2)["plans"] == {"compensate": ["cancel flight", "refund"]}
def test_irreversible_escalates(): assert run(3)["escalate"]
