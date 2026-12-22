"""Tests for the per-visitor view state of AEOZdash."""

from typing import Any

import pytest

from aeoz.applications.aeozdash.viewstate import (
    CONFIG_RENDERERS,
    VISITOR_SESSION_KEY,
    VisitorView,
    VisitorViews,
)


class TestVisitorViews:
    def test_a_new_visitor_gets_an_id_and_a_fresh_view(self) -> None:
        session: dict[str, Any] = {}
        view = VisitorViews().view(session)
        assert isinstance(session[VISITOR_SESSION_KEY], str) and session[VISITOR_SESSION_KEY]
        assert view.config_update_latest == {}
        assert view.config_visible == {renderer: False for renderer in CONFIG_RENDERERS}

    def test_the_same_session_keeps_its_view(self) -> None:
        views = VisitorViews()
        session: dict[str, Any] = {}
        views.view(session).config_visible["config-visible-read-only"] = True
        assert views.view(session).config_visible["config-visible-read-only"] is True
        assert len(views) == 1

    def test_visitors_do_not_share_their_views(self) -> None:
        views = VisitorViews()
        first: dict[str, Any] = {}
        second: dict[str, Any] = {}
        views.view(first).config_update_latest["general.latitude"] = {
            "error": "boom",
            "value": "1",
            "open": True,
        }
        views.view(first).config_visible["config-visible-read-only"] = True
        other = views.view(second)
        assert first[VISITOR_SESSION_KEY] != second[VISITOR_SESSION_KEY]
        assert other.config_update_latest == {}
        assert other.config_visible["config-visible-read-only"] is False

    def test_the_session_holds_only_the_visitor_id(self) -> None:
        session: dict[str, Any] = {}
        view = VisitorViews().view(session)
        view.config_update_latest["general.latitude"] = {"error": None, "value": "1", "open": True}
        assert list(session) == [VISITOR_SESSION_KEY]

    def test_an_unknown_id_gets_a_fresh_view_and_keeps_its_id(self) -> None:
        session: dict[str, Any] = {VISITOR_SESSION_KEY: "dropped"}
        assert VisitorViews().view(session) == VisitorView()
        assert session[VISITOR_SESSION_KEY] == "dropped"

    def test_the_visitor_unseen_the_longest_is_dropped(self) -> None:
        views = VisitorViews(max_visitors=2)
        first: dict[str, Any] = {}
        second: dict[str, Any] = {}
        third: dict[str, Any] = {}
        views.view(first).config_visible["config-visible-read-only"] = True
        views.view(second).config_visible["config-visible-read-only"] = True
        views.view(first)  # seen again
        views.view(third)
        assert len(views) == 2
        assert views.view(first).config_visible["config-visible-read-only"] is True
        assert views.view(second).config_visible["config-visible-read-only"] is False

    def test_at_least_one_visitor(self) -> None:
        with pytest.raises(ValueError):
            VisitorViews(max_visitors=0)
