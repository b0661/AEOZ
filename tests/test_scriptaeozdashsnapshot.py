"""Tests for the script that compares snapshots of the rendered AEOZdash pages."""

from pathlib import Path

import pytest
from conftest import load_script

aeozdash_snapshot = load_script("aeozdash_snapshot")

PAGE = '<div class="a b" hx-vals=\'{"x": 1, "y": 2}\'>About dev1234567890123456</div>'


def write(snapshot: Path, page: str, routes: str = "/ GET\n") -> Path:
    """Write a snapshot of one page and the route table."""
    (snapshot / "online").mkdir(parents=True)
    (snapshot / "online" / "get00.html").write_text(page, encoding="utf-8")
    (snapshot / "online" / "routes.txt").write_text(routes, encoding="utf-8")
    return snapshot


@pytest.mark.parametrize(
    ("page", "routes", "differ"),
    [
        (
            '<div hx-vals=\'{"y":2,"x":1}\' class="a b">About dev6543210987654321</div>',
            "/ GET\n",
            0,
        ),
        ('<div class="a c">About</div>', "/ GET\n", 1),
        (PAGE, "/ GET\n/x GET\n", 1),
    ],
    ids=["same-but-attribute-order-and-version", "changed-page", "added-route"],
)
def test_compare(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], page: str, routes: str, differ: int
) -> None:
    """Attribute order, hx-vals formatting and the dev version do not count; changes do."""
    old = write(tmp_path / "old", PAGE)
    new = write(tmp_path / "new", page, routes)
    assert aeozdash_snapshot.main(["compare", str(old), str(new)]) == differ
    assert f"2 files compared, {differ} differ" in capsys.readouterr().out
