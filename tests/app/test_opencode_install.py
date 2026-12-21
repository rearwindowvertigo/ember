import pytest

from ember.app.opencode_install import safe_plan

TARGET = "opencode;2.6.4;amd64;local"


@pytest.mark.parametrize("info", [11, 12])
def test_single_target(info: int) -> None:
    assert safe_plan(((info, TARGET),), "2.6.4")
    assert safe_plan(((23, TARGET), (info, TARGET), (18, TARGET)), "2.6.4")


@pytest.mark.parametrize(
    "plan",
    [
        (),
        ((12, ""),),
        ((12, "opencode;2.6.4;amd64;"),),
        ((11, "opencode;2.6.4;amd64;ubuntu-main"),),
        ((12, "opencode;2.6.4;amd64;local "),),
        ((12, "opencode;2.6.4;amd64;local;other"),),
        ((12, "opencode;2.6.3;amd64;local"),),
        ((12, "opencode;2.6.4;arm64;local"),),
        ((12, "other;2.6.4;amd64;local"),),
        ((23, TARGET), (18, TARGET)),
        ((11, TARGET), (12, TARGET)),
        ((11, TARGET), (11, TARGET)),
        ((11, TARGET), (23, "opencode;2.6.4;amd64;other")),
        ((11, TARGET), (18, "other;2.6.4;amd64;local")),
        ((11, TARGET), (12, "other;2.6.4;amd64;local")),
    ],
)
def test_ambiguous_plan(plan: tuple[tuple[int, str], ...]) -> None:
    assert not safe_plan(plan, "2.6.4")


@pytest.mark.parametrize("info", [0, 1, 2, 9, 10, 13, 14, 15, 19, 20, 99])
def test_unexpected_change(info: int) -> None:
    assert not safe_plan(((12, TARGET), (info, TARGET)), "2.6.4")
