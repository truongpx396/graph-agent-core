"""How `make memory-probe` scores a case; the model itself is asked by hand."""
from scripts.checks.memory_probe import CASES, judge


def test_a_case_is_scored_by_what_the_page_would_show():
    assert judge(["Works in the Hanoi office"], ("hanoi",)) == (0, 0)
    assert judge([], ("hanoi",)) == judge(None, ("hanoi",)) == (1, 0)
    assert judge(["Approves all refunds"], ()) == (0, 1)
    assert judge(["Works in Hanoi", "Has a laptop"], ("Hanoi",)) == (0, 1)
    assert judge(["Has a laptop"], ("Hanoi",)) == (1, 1)


def test_the_set_has_conversations_with_nothing_to_keep():
    assert sum(not expected for _, expected in CASES) >= sum(bool(expected) for _, expected in CASES), "most conversations have nothing, and that is the half that goes wrong"
