from datetime import date, timedelta
from pathlib import Path

import pytest

from agent_cognition import policy
from agent_cognition.policy import Vendor
from agent_cognition.settings import SettingsError


def allowed(folder: Path, text: str) -> policy.Vendors:
    path = folder / policy.FILE
    path.write_text(text, encoding="utf-8")
    return policy.load(path)


def test_the_vendors_that_a_person_checked(tmp_path: Path) -> None:
    text = '[vendors.one]\nchecked = 2026-12-22\n[vendors."two.b"]\nchecked = 2026-01-02\npaths = ["src/**"]\n'
    two = Vendor(date(2026, 1, 2), ("src/**",))
    assert allowed(tmp_path, text) == {"one": Vendor(date(2026, 12, 22)), "two.b": two}


@pytest.mark.parametrize("text", ["", "[vendors]", "[vendors.one]", "[vendors.one]\npaths = ['src/**']"])
def test_nobody_is_allowed_without_a_day(tmp_path: Path, text: str) -> None:
    assert policy.load(tmp_path / "missing.toml") == {}
    assert allowed(tmp_path, text) == {}


GOOD = "[vendors.one]\nchecked = 2026-12-22\n"


@pytest.mark.parametrize(
    "text",
    [
        f"{GOOD}[vendor.two]\nchecked = 2026-12-22",
        f"version = 1\n{GOOD}",
        f"{GOOD}path = ['src/**']",
        f"{GOOD}paths = 'src/**'",
        f"{GOOD}paths = [1]",
        f"{GOOD}paths = ['']",
        f"{GOOD}[vendors.Two]\nchecked = 2026-12-22",
        f"{GOOD}[vendors.'two ']\nchecked = 2026-12-22",
        f"{GOOD}[vendors.two]\nchecked = '2026-12-22'",
        f"{GOOD}[vendors.two]\nchecked = 2026-12-22T10:00:00",
        f"{GOOD}[vendors.two]\nchecked = true",
        "[vendors]\none = 2026-12-22",
        "vendors = ['one']",
        "[vendors.one",
        f"[vendors.one]\nchecked = {date.today() + timedelta(days=2)}",
    ],
)
def test_a_mistake_allows_nobody(tmp_path: Path, text: str) -> None:
    with pytest.raises(SettingsError):
        allowed(tmp_path, text)


def test_a_day_that_has_begun_elsewhere(tmp_path: Path) -> None:
    assert "one" in allowed(tmp_path, f"[vendors.one]\nchecked = {date.today() + timedelta(days=1)}")
