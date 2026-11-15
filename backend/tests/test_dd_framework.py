import pytest

from panel.dd import framework


def test_framework_has_16_checkpoints_matching_appendix_a():
    cps = framework.CHECKPOINTS
    assert len(cps) == 16
    assert [c.id for c in cps] == [
        "1-1", "1-2", "1-3", "1-4", "2-1", "2-2", "2-3", "3-1", "3-2", "3-3",
        "4-1", "4-2", "4-3", "5-1", "5-2", "5-3"]
    assert framework.checkpoint("1-2").question == "近三年核心人员有没有离职？投研人员流失率是多少？"
    assert {c.id for c in cps if not c.ask_when_missing} == {"4-1", "5-1", "5-2"}
    c11 = framework.checkpoint("1-1")
    assert (c11.default_public, c11.default_private) == ("grounded", "interview")
    c12 = framework.checkpoint("1-2")
    assert (c12.default_public, c12.default_private) == ("interview", "interview")
    c22 = framework.checkpoint("2-2")
    assert (c22.default_public, c22.default_private) == ("grounded", "missing")
    assert {c.id for c in cps if c.performance} == {"2-2", "2-3", "3-3", "4-1", "4-2", "4-3"}
    assert all(c.query and c.materials and c.title for c in cps)
    assert all(c.default_public in framework.STATUSES and c.default_private in framework.STATUSES
               for c in cps)
    assert [p for p, _ in framework.PARTS] == ["1", "2", "3", "4", "5"]
    assert {c.part for c in cps} == {"1", "2", "3", "4", "5"}
    with pytest.raises(KeyError):
        framework.checkpoint("9-9")
