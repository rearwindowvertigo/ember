import threading
import time
from collections.abc import Mapping
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QFontMetrics, QMouseEvent, QPainter, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)
from pytestqt.qtbot import QtBot

from ember import benchmark_recommendations, benchmarks, choices, db
from ember.app import theme, widgets
from ember.app.context import AppContext
from ember.app.screens.benchmarks import (
    BenchmarksScreen,
    RecommendationChart,
    _badge_position,
    _chart_hit,
    _scale_cost,
    _score_ticks,
    _whole_dollar_ticks,
)
from ember.app.screens.effort_matrix import EffortMatrixDialog
from ember.app.screens.menu import MenuScreen
from ember.app.window import MainWindow
from ember.benchmark_sources import SOURCES, Observation, SourceError
from ember.engines import models, status


def _context(env: dict[str, str], qtbot: QtBot) -> AppContext:
    context = AppContext(env)
    with qtbot.waitSignal(context.settings_changed, timeout=5000):
        context.reload_settings()
    return context


def _screen(env: dict[str, str], qtbot: QtBot) -> BenchmarksScreen:
    screen = BenchmarksScreen(_context(env, qtbot))
    qtbot.addWidget(screen)
    qtbot.waitUntil(lambda: screen.chart.report is not None, timeout=5000)
    return screen


def _texts(widget: QWidget) -> list[str]:
    return [
        line.text() for line in widget.findChildren(QLabel) if line.isVisibleTo(widget)
    ]


def _route_buttons(screen: BenchmarksScreen) -> list[QPushButton]:
    return [routes.button for routes in screen._route_rows.values()]


def _route_texts(screen: BenchmarksScreen) -> list[str]:
    return [
        text
        for details in screen.findChildren(QTextEdit)
        if details.isVisibleTo(screen)
        for text in details.toPlainText().splitlines()
    ]


def _pick_margin(screen: BenchmarksScreen, value: str) -> None:
    assert screen.margin.set_value(value)
    screen.margin.activated.emit(screen.margin.currentIndex())


def _wait_for_report(screen: BenchmarksScreen, qtbot: QtBot) -> None:
    expected = benchmark_recommendations.read(screen.context.env)
    qtbot.waitUntil(
        lambda: (
            screen.chart.report == expected
            and screen.rank_status.text() != "Saving lead settings…"
            and screen.rank_status.text() != "Reading saved lead recommendations…"
        ),
        timeout=5000,
    )


def _connections(env: dict[str, str], *connected: str) -> None:
    entries = {
        app: status.EngineStatus(
            engine=app,
            state=status.CONNECTED if app in connected else status.NOT_SIGNED_IN,
            reason=None,
            installed=True,
            binary=None,
            version=None,
            signed_in=app in connected,
            connected=app in connected,
            requirements=(),
            checked_at=10.0,
        ).to_json()
        for app in status.ENGINES
    }
    status.save_cache_file(status.cache_path(env), {"engines": entries}, env)


def _catalogue(env: dict[str, str], app: str, *entries: models.Model) -> None:
    catalogue = models.ModelList(entries, models.CACHE, 10.0, None)
    status.save_cache_file(
        models.cache_path(app, env),
        {**catalogue.to_json(), "format_version": models.CACHE_VERSION},
        env,
    )


def _row(model: str, effort: str, score: float, cost: float) -> Observation:
    return Observation(
        model=model,
        model_creator="OpenAI",
        model_release_date="2026-06-01",
        harness=None,
        effort=effort,
        metrics={"intelligence_index": score, "task_usd": cost},
    )


def _unavailable() -> list[Observation]:
    raise SourceError("fixture unavailable")


@pytest.fixture
def no_refresh(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    calls: list[object] = []

    def unexpected(*args: object, **kwargs: object) -> None:
        calls.append((args, kwargs))
        raise AssertionError("Unexpected benchmark download or model discovery")

    monkeypatch.setattr(benchmarks, "read", unexpected)
    monkeypatch.setattr(benchmarks, "read_artificial_analysis", unexpected)
    monkeypatch.setattr(models, "_read_codex", unexpected)
    monkeypatch.setattr(models, "_read_opencode", unexpected)
    monkeypatch.setattr(status, "_check_all", unexpected)
    return calls


def _index(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch, *rows: Observation
) -> None:
    benchmarks.configure_artificial_analysis("fixture-key", env)
    with monkeypatch.context() as patch:
        patch.setattr(
            benchmarks, "read_artificial_analysis", lambda _key: ("5.0", list(rows))
        )
        assert benchmarks.refresh(env)["status"] == "ok"


@pytest.fixture
def comparable(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch, no_refresh: list[object]
) -> list[object]:
    _connections(env, "codex", "opencode")
    _catalogue(
        env,
        "codex",
        models.Model("gpt-6.2-sol", "Sol", ("low", "high")),
        models.Model("gpt-6.3", "GPT-6.3", ("high",)),
    )
    _catalogue(
        env,
        "opencode",
        models.Model("openrouter/openai/gpt-6.2-sol", "Sol", ("low",)),
    )
    _index(
        env,
        monkeypatch,
        _row("GPT-6.2 Sol", "low", 59.8, 0.01),
        _row("GPT-6.2 Sol", "high", 61.2, 0.15),
        _row("GPT-6.3", "high", 64.8, 0.8),
    )
    return no_refresh


def test_saved_lead_settings_use_the_same_report_in_a_new_screen(
    env: dict[str, str], qtbot: QtBot, comparable: list[object]
) -> None:
    screen = _screen(env, qtbot)
    _wait_for_report(screen, qtbot)
    assert screen.margin.closed_text() == "5"
    assert screen.lead_apps["all"].isChecked()
    assert not screen.one_per_model.isChecked()
    assert screen.rank_status.text() == "Best comparable score 64.8 · Cutoff 59.8"
    assert "1. GPT-6.2 Sol" in _texts(screen)
    assert "3. GPT-6.3" in _texts(screen)
    reference = "Highest score: GPT-6.3 · high — 64.8 points · $0.8 per Index task"
    assert reference in _texts(screen)
    assert "low · 2026-06-01" in _texts(screen)
    assert {"59.8", "5", "0.01"} <= set(_texts(screen))
    assert _route_texts(screen) == []

    with qtbot.waitSignal(screen.context.settings_changed):
        screen.one_per_model.click()
    _wait_for_report(screen, qtbot)
    assert "2. GPT-6.3" in _texts(screen)
    assert "3. GPT-6.3" not in _texts(screen)

    with qtbot.waitSignal(screen.context.settings_changed):
        screen.lead_apps["codex"].click()
    _wait_for_report(screen, qtbot)
    assert screen.rank_status.text() == "Best comparable score 59.8 · Cutoff 54.8"
    reference = "Highest score: GPT-6.2 Sol · low — 59.8 points · $0.01 per Index task"
    assert reference in _texts(screen)
    assert "100.0% of reference score" in _texts(screen)
    assert "100.0% of reference cost" in _texts(screen)
    assert screen.lead_apps["opencode"].isChecked()
    assert not screen.lead_apps["all"].isChecked()

    with qtbot.waitSignal(screen.context.settings_changed):
        screen.lead_apps["codex"].click()
    with qtbot.waitSignal(screen.context.settings_changed):
        _pick_margin(screen, "0")
    _wait_for_report(screen, qtbot)
    assert not screen.lead_apps["all"].isChecked()
    assert screen.rank_status.text() == "Best comparable score 64.8 · Cutoff 64.8"
    assert "1. GPT-6.3" in _texts(screen)
    assert "1. GPT-6.2 Sol" not in _texts(screen)
    [best] = _route_buttons(screen)
    best.click()
    assert _route_texts(screen) == ["Codex · gpt-6.3 @ high"]

    new_screen = _screen(env, qtbot)
    assert new_screen.margin.closed_text() == "0"
    assert new_screen.one_per_model.isChecked()
    assert new_screen.lead_apps["codex"].isChecked()
    assert new_screen.lead_apps["opencode"].isChecked()
    assert not new_screen.lead_apps["all"].isChecked()
    assert new_screen.chart.report == screen.chart.report
    assert _route_texts(new_screen) == []
    assert comparable == []


def test_recommendation_expansion_and_focus_follow_the_saved_pairs(
    env: dict[str, str],
    qtbot: QtBot,
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
    comparable: list[object],
) -> None:
    screen = _screen(env, qtbot)
    screen.resize(576, 480)
    screen.show()
    with qtbot.waitActive(screen):
        screen.activateWindow()
    widgets.install_focus_tracking(qapp)
    area = screen.findChild(QScrollArea)
    assert area is not None
    viewport = area.viewport()
    low, high, _ = _route_buttons(screen)
    low.click()
    low.setFocus()
    qtbot.keyClick(screen, Qt.Key.Key_Tab)
    assert qapp.focusWidget() is high
    qtbot.keyClick(high, Qt.Key.Key_Space)

    sol_high = _row("GPT-6.2 Sol", "high", 61.2, 0.12)
    best = _row("GPT-6.3", "high", 64.8, 0.8)
    _index(env, monkeypatch, sol_high, best)
    _wait_for_report(screen, qtbot)
    first, second = _route_buttons(screen)
    assert first is not high
    assert widgets.focus_visible(first)
    qtbot.waitUntil(
        lambda: viewport.rect().contains(first.mapTo(viewport, first.rect().center()))
    )
    assert first.isChecked() and not second.isChecked()
    assert _route_texts(screen) == ["Codex · gpt-6.2-sol @ high"]

    configured: Observation = {**sol_high, "configuration": "Standard"}
    _index(env, monkeypatch, configured, best)
    _wait_for_report(screen, qtbot)
    first, second = _route_buttons(screen)
    assert qapp.focusWidget() is first
    assert "Standard" in first.accessibleName()
    assert _route_texts(screen) == []

    qtbot.keyClick(screen, Qt.Key.Key_Tab)
    assert qapp.focusWidget() is second
    qtbot.keyClick(second, Qt.Key.Key_Space)
    _index(env, monkeypatch, configured)
    _wait_for_report(screen, qtbot)
    [first] = _route_buttons(screen)
    assert qapp.focusWidget() is first
    assert _route_texts(screen) == []

    _connections(env)
    _wait_for_report(screen, qtbot)
    assert not _route_buttons(screen)
    assert qapp.focusWidget() is screen.margin

    screen.aa_key.setFocus()
    _connections(env, "codex")
    _wait_for_report(screen, qtbot)
    assert _route_buttons(screen)
    assert _route_texts(screen) == []
    assert qapp.focusWidget() is screen.aa_key
    assert comparable == []


def test_route_buttons_accept_tab_immediately_after_redraw(
    env: dict[str, str], qtbot: QtBot, comparable: list[object]
) -> None:
    screen = _screen(env, qtbot)
    screen.show()
    with qtbot.waitActive(screen):
        screen.activateWindow()
    report = screen.chart.report
    assert report is not None
    original, _, _ = _route_buttons(screen)
    original.setFocus(Qt.FocusReason.TabFocusReason)

    screen._draw_recommendations(report)
    first, second, _ = _route_buttons(screen)
    assert first is not original and first.hasFocus()
    qtbot.keyClick(screen, Qt.Key.Key_Tab)
    assert second.hasFocus()
    assert comparable == []


def test_saved_report_redraw_keeps_route_focus_while_window_is_inactive(
    env: dict[str, str],
    qtbot: QtBot,
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
    comparable: list[object],
) -> None:
    window = MainWindow(_context(env, qtbot), has_tray=False, quit_app=lambda: None)
    qtbot.addWidget(window)
    window.show()
    window.show_screen("benchmarks")
    screen = window.screen_widget("benchmarks")
    assert isinstance(screen, BenchmarksScreen)
    _wait_for_report(screen, qtbot)
    with qtbot.waitActive(window):
        window.activateWindow()
    _, high, _ = _route_buttons(screen)
    high.setFocus(Qt.FocusReason.TabFocusReason)
    qtbot.keyClick(high, Qt.Key.Key_Space)
    assert high.hasFocus() and high.isChecked()

    other = QLineEdit()
    qtbot.addWidget(other)
    other.show()
    with qtbot.waitActive(other):
        other.activateWindow()
    assert not high.hasFocus() and window.focusWidget() is high
    _index(
        env,
        monkeypatch,
        _row("GPT-6.2 Sol", "high", 61.2, 0.12),
        _row("GPT-6.3", "high", 64.8, 0.8),
    )
    _wait_for_report(screen, qtbot)
    replacement, _ = _route_buttons(screen)
    assert replacement is not high and replacement.isChecked()
    assert qapp.activeWindow() is other
    with qtbot.waitActive(window):
        window.activateWindow()
    assert qapp.focusWidget() is replacement
    assert _route_texts(screen) == ["Codex · gpt-6.2-sol @ high"]
    assert comparable == []


def test_reference_uses_the_cheapest_top_score_from_all_comparable_pairs(
    env: dict[str, str],
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    no_refresh: list[object],
) -> None:
    _connections(env, "codex")
    _catalogue(
        env,
        "codex",
        models.Model("gpt-6.2-sol", "Sol", ("high", "xhigh", "max")),
        models.Model("gpt-6.3", "GPT-6.3", ("high", "max")),
    )
    choices.set_settings({choices.BENCHMARK_SCORE_MARGIN: "10"}, env=env)
    _index(
        env,
        monkeypatch,
        _row("GPT-6.2 Sol", "high", 54.8, 0.5636),
        _row("GPT-6.2 Sol", "xhigh", 55.6, 0.648),
        _row("GPT-6.2 Sol", "max", 57.3, 1.0144),
        {**_row("GPT-6.3", "max", 64.8, 26.5386), "configuration": "Standard"},
        _row("GPT-6.3", "high", 64.8, 30),
    )
    screen = _screen(env, qtbot)
    assert screen.chart.report is not None
    assert [point["model"] for point in screen.chart.report["recommendations"]] == [
        "GPT-6.2 Sol"
    ] * 3
    assert {
        "Highest score: GPT-6.3 · max · Standard — 64.8 points · "
        "$26.5386 per Index task",
        "84.6% of reference score",
        "85.8% of reference score",
        "88.4% of reference score",
        "2.1% of reference cost",
        "2.4% of reference cost",
        "3.8% of reference cost",
    } <= set(_texts(screen))
    assert no_refresh == []


def test_cache_creation_dynamic_all_and_unavailable_explicit_choices(
    env: dict[str, str],
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    no_refresh: list[object],
) -> None:
    _index(env, monkeypatch, _row("GPT-6.3", "high", 64.8, 0.8))
    screen = _screen(env, qtbot)
    assert screen.lead_apps["codex"].isHidden()

    _connections(env, "codex")
    qtbot.waitUntil(lambda: not screen.lead_apps["codex"].isHidden())
    assert screen.rank_status.text() == "Refresh model catalogues in Engines for Codex."
    assert not screen.open_engines.isHidden()

    _catalogue(env, "codex", models.Model("gpt-6.3", "GPT-6.3", ("high",)))
    qtbot.waitUntil(lambda: "1. GPT-6.3" in _texts(screen))
    _connections(env, "codex", "opencode")
    qtbot.waitUntil(lambda: not screen.lead_apps["opencode"].isHidden())
    assert screen.lead_apps["all"].isChecked()
    assert screen.lead_apps["opencode"].isChecked()
    with qtbot.waitSignal(screen.context.settings_changed):
        screen.lead_apps["opencode"].click()

    _connections(env, "opencode", "claude")
    qtbot.waitUntil(
        lambda: screen.lead_apps["codex"].accessibleName() == "Codex (unavailable)"
    )
    assert screen.lead_apps["codex"].isChecked()
    assert not screen.lead_apps["claude"].isChecked()
    with qtbot.waitSignal(screen.context.settings_changed):
        screen.lead_apps["codex"].click()
    _wait_for_report(screen, qtbot)
    assert screen.lead_apps["codex"].isHidden()
    assert "Select at least one lead app" in screen.rank_status.text()
    assert screen.context.setting(choices.BENCHMARK_LEAD_APPS) == []
    with qtbot.waitSignal(screen.context.settings_changed):
        screen.lead_apps["all"].click()
    _wait_for_report(screen, qtbot)
    assert screen.lead_apps["opencode"].isChecked()
    assert screen.lead_apps["claude"].isChecked()
    assert no_refresh == []


def test_shown_and_engine_signal_read_saved_inputs(
    env: dict[str, str],
    qtbot: QtBot,
    comparable: list[object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    screen = _screen(env, qtbot)
    choices.set_settings({choices.BENCHMARK_SCORE_MARGIN: "12"}, env=env)
    screen.shown()
    _wait_for_report(screen, qtbot)
    assert screen.margin.closed_text() == "12"

    cached = status.cached(env)
    assert cached is not None
    cached["codex"] = replace(cached["codex"], connected=False)
    monkeypatch.setattr(status, "cached", lambda _env: cached)
    screen.context.engines_changed.emit(cached)
    _wait_for_report(screen, qtbot)
    assert screen.lead_apps["codex"].isHidden()
    assert screen.rank_status.text() == "Best comparable score 59.8 · Cutoff 47.8"
    assert comparable == []


@pytest.mark.parametrize("failure", ["busy", "stale"])
def test_rapid_saves_render_only_confirmed_settings_after_a_failure(
    env: dict[str, str],
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    comparable: list[object],
    failure: str,
) -> None:
    screen = _screen(env, qtbot)
    set_settings = choices.set_settings
    entered, release = threading.Event(), threading.Event()

    if failure == "stale":
        set_settings({choices.BENCHMARK_SCORE_MARGIN: "3"}, env=env)

    def delayed(
        values: dict[str, object],
        *,
        expect_generation: int | None = None,
        env: Mapping[str, str] | None = None,
    ) -> dict[str, object]:
        if values == {choices.BENCHMARK_SCORE_MARGIN: "0"}:
            entered.set()
            assert release.wait(5)
            if failure == "busy":
                raise db.DatabaseBusyError("fixture")
        return set_settings(values, expect_generation=expect_generation, env=env)

    monkeypatch.setattr(choices, "set_settings", delayed)
    try:
        _pick_margin(screen, "0")
        qtbot.waitUntil(entered.is_set)
        screen.one_per_model.click()
        _pick_margin(screen, "8")
        assert screen.rank_status.text() == "Saving lead settings…"
        assert "1. GPT-6.2 Sol" not in _texts(screen)
    finally:
        release.set()
    expected = "8" if failure == "busy" else "3"
    qtbot.waitUntil(
        lambda: screen.context.setting(choices.BENCHMARK_SCORE_MARGIN) == expected
    )
    _wait_for_report(screen, qtbot)
    assert screen.margin.closed_text() == expected
    assert screen.one_per_model.isChecked() is (failure == "busy")
    assert ("1. GPT-6.2 Sol" in _texts(screen)) is (failure == "busy")
    assert comparable == []


def test_evidence_card_keyboard_focus_and_empty_refresh(
    env: dict[str, str],
    qtbot: QtBot,
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    screen = _screen(env, qtbot)
    screen.show()
    with qtbot.waitActive(screen):
        screen.activateWindow()
    widgets.install_focus_tracking(qapp)

    public = screen.public_card.toggle
    worker = screen.worker_card.toggle
    for button, title in ((public, "Public sources"), (worker, "Worker evidence")):
        assert button.accessibleName() == title
        assert button.isChecked() and button.accessibleDescription() == "Expanded"

    screen.aa_key.setFocus()
    qtbot.keyClick(screen, Qt.Key.Key_Tab)
    assert widgets.focus_visible(public)
    qtbot.keyClick(public, Qt.Key.Key_Space)
    assert public.accessibleDescription() == "Collapsed"
    assert _texts(screen.public_card) == ["Public sources"]
    assert screen.benchmark_summary.isVisible()

    qtbot.keyClick(screen, Qt.Key.Key_Tab)
    assert widgets.focus_visible(worker)
    qtbot.keyClick(screen, Qt.Key.Key_Backtab)
    assert widgets.focus_visible(public)

    refresh = benchmarks.refresh
    entered, release = threading.Event(), threading.Event()

    def delayed(env: Mapping[str, str]) -> benchmarks.Report:
        entered.set()
        assert release.wait(5)
        return refresh(env)

    monkeypatch.setattr(benchmarks, "refresh", delayed)
    try:
        screen.refresh_button.click()
        qtbot.waitUntil(entered.is_set)
        qtbot.keyClick(public, Qt.Key.Key_Space)
        qtbot.keyClick(screen, Qt.Key.Key_Tab)
        assert widgets.focus_visible(worker)
        qtbot.keyClick(worker, Qt.Key.Key_Space)
    finally:
        release.set()

    qtbot.waitUntil(lambda: not screen._refreshing and not screen._reading)
    assert "shortlist worker models" in screen.refresh_status.text()
    assert public.isChecked() and public.accessibleDescription() == "Expanded"
    assert len(_texts(screen.public_card)) > 1
    assert not worker.isChecked() and worker.accessibleDescription() == "Collapsed"
    assert _texts(screen.worker_card) == ["Worker evidence"]
    assert widgets.focus_visible(worker)


def test_benchmarks_show_external_refresh_and_collapse_related_results(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    choices.set_settings(
        {
            "shortlist.codex": ["gpt-5@high"],
            "routing.pool": {"codex:gpt-5": {"scores": {}, "notes": "Owner evidence"}},
        },
        env=env,
    )
    for key, source in SOURCES.items():
        monkeypatch.setitem(SOURCES, key, replace(source, read=_unavailable))
    screen = _screen(env, qtbot)
    assert "No matching benchmark for this setup." not in _texts(screen)
    assert screen.related.isHidden()

    key = "terminal-bench-4.1"
    sample = Observation(
        model="GPT-5",
        harness="Codex",
        effort="high",
        metrics={"resolution": 63.25, "attempt_usd": 1.25, "pass_usd": 2},
    )
    monkeypatch.setitem(SOURCES, key, replace(SOURCES[key], read=lambda: [sample]))
    benchmarks.refresh(env)
    exact = (
        "Terminal-Bench 4.1 · Resolved % 63.25 · USD / attempt 1.25 · USD / pass 2\n"
        "GPT-5 · high · Codex"
    )
    qtbot.waitUntil(lambda: exact in _texts(screen), timeout=5000)
    assert "1/1 pool workers" in screen.benchmark_summary.text()
    assert "Owner evidence" not in _texts(screen)
    assert any("last checked" in text for text in _texts(screen))
    assert any("fixture unavailable" in text for text in _texts(screen))

    sample["metrics"]["resolution"] = 64.5
    benchmarks.refresh(env)
    updated = exact.replace("63.25", "64.5")
    qtbot.waitUntil(lambda: updated in _texts(screen), timeout=5000)
    assert exact not in _texts(screen)

    choices.set_settings({"shortlist.codex": ["gpt-5@low"]}, env=env)
    with qtbot.waitSignal(screen.context.settings_changed, timeout=5000):
        screen.context.reload_settings()
    qtbot.waitUntil(lambda: not screen.related.isHidden())
    assert updated not in _texts(screen)
    assert "No matching benchmark for this setup." in _texts(screen)
    screen.related.click()
    assert updated in _texts(screen)
    assert "Different effort." in _texts(screen)

    screen.worker_card.toggle.click()
    assert screen.related.isChecked() and not screen.related.isVisibleTo(screen)
    assert _texts(screen.worker_card) == ["Worker evidence"]
    assert any("last checked" in text for text in _texts(screen.public_card))
    screen.public_card.toggle.click()
    screen.worker_card.toggle.click()
    assert updated in _texts(screen.worker_card)
    assert _texts(screen.public_card) == ["Public sources"]
    screen.worker_card.toggle.click()

    benchmarks.cache_path(env).write_text("invalid cache")
    qtbot.waitUntil(lambda: screen.related.isHidden())
    assert _texts(screen.public_card) == ["Public sources"]
    assert _texts(screen.worker_card) == ["Worker evidence"]
    screen.public_card.toggle.click()
    assert "Could not read saved source statuses." in _texts(screen.public_card)
    screen.worker_card.toggle.click()
    assert "Could not read saved worker evidence." in _texts(screen.worker_card)
    assert not screen.related.isChecked()
    assert updated not in _texts(screen)


def test_masked_key_cancellation_and_effort_matrix(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key, source in SOURCES.items():
        monkeypatch.setitem(SOURCES, key, replace(source, read=_unavailable))
    calls: list[str] = []

    def reference(key: str) -> tuple[str, list[Observation]]:
        calls.append(key)
        return "5.0", [
            Observation(
                model="Claude Opus 5.5",
                model_creator="Anthropic",
                harness=None,
                effort="medium",
                configuration="Default Fallback",
                metrics={"intelligence_index": 55, "task_usd": 1.25},
            )
        ]

    monkeypatch.setattr(benchmarks, "read_artificial_analysis", reference)
    choices.set_settings(
        {
            "shortlist.claude": ["opus@medium", "sonnet@low"],
            "routing.pool": {"claude:opus": {"scores": {}}},
        },
        env=env,
    )
    screen = _screen(env, qtbot)
    assert screen.aa_matrix.isHidden()
    assert screen.aa_remove.isHidden()

    def enter(dialog: QDialog) -> int:
        field = dialog.findChild(QLineEdit)
        assert field is not None and field.echoMode() == QLineEdit.EchoMode.Password
        assert field.text() == ""
        field.setText("fixture-key")
        return QDialog.DialogCode.Accepted

    with monkeypatch.context() as patch:
        patch.setattr(QDialog, "exec", enter)
        screen.aa_key.click()
    qtbot.waitUntil(lambda: screen.aa_status.text().startswith("API key saved."))
    assert not calls

    screen = _screen(env, qtbot)
    assert screen.aa_key.text() == "Replace API key"
    assert not screen.aa_remove.isHidden()

    def cancel(dialog: QDialog) -> int:
        enter(dialog)
        field = dialog.findChild(QLineEdit)
        assert field is not None
        field.setText("discarded-key")
        return QDialog.DialogCode.Rejected

    with monkeypatch.context() as patch:
        patch.setattr(QDialog, "exec", cancel)
        screen.aa_key.click()

    screen.refresh_button.click()
    qtbot.waitUntil(
        lambda: (
            screen.aa_matrix.isEnabled() and "last checked" in screen.aa_status.text()
        )
    )
    assert calls == ["fixture-key"]
    assert "Artificial Analysis model reference" in _texts(screen)

    opened = False

    def matrix(dialog: QDialog) -> int:
        nonlocal opened
        opened = True
        assert isinstance(dialog, EffortMatrixDialog)
        assert dialog.view.value() == "heatmap"
        heatmap = dialog.heatmap.model()
        assert heatmap.rowCount() == 2
        assert heatmap.index(0, 1).data() == "—"
        assert heatmap.index(0, 2).data() == "55 (preferred)"
        assert heatmap.index(1, 0).data() == "claude:sonnet"
        assert heatmap.index(1, 1).data() == "— (preferred)"
        dialog.view.buttons()[1].click()
        details = dialog.details.model()
        assert details.rowCount() == 10
        [measured] = dialog.details.findItems("1.2500", Qt.MatchFlag.MatchExactly)
        row = measured.row()
        assert details.index(row, 1).data() == "Claude Opus 5.5"
        assert details.index(row, 3).data() == "Default Fallback"
        return QDialog.DialogCode.Rejected

    with monkeypatch.context() as patch:
        patch.setattr(QDialog, "exec", matrix)
        screen.aa_matrix.click()
    assert opened
    screen.aa_remove.click()
    qtbot.waitUntil(screen.aa_matrix.isHidden)
    assert screen.aa_key.text() == "Add API key"
    assert calls == ["fixture-key"]


def test_explicit_index_only_refresh_retains_due_data_and_ignores_double_click(
    env: dict[str, str],
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    no_refresh: list[object],
) -> None:
    _connections(env, "codex")
    _catalogue(env, "codex", models.Model("gpt-6.3", "GPT-6.3", ("high",)))
    _index(env, monkeypatch, _row("GPT-6.3", "high", 64.8, 0.8))
    original_time = time.time()
    monkeypatch.setattr(
        benchmarks,
        "time",
        SimpleNamespace(
            time=lambda: original_time + benchmarks.MAX_CHECK_AGE + 60,
            strftime=time.strftime,
            gmtime=time.gmtime,
        ),
    )
    screen = _screen(env, qtbot)
    assert "refresh due" in screen.aa_status.text()
    assert "1. GPT-6.3" in _texts(screen)
    entered, release = threading.Event(), threading.Event()
    calls: list[str] = []

    def fail(key: str) -> tuple[str, list[Observation]]:
        calls.append(key)
        entered.set()
        assert release.wait(5)
        raise SourceError("fixture Index error")

    monkeypatch.setattr(benchmarks, "read_artificial_analysis", fail)
    try:
        screen.refresh_button.click()
        qtbot.waitUntil(entered.is_set)
        assert screen.refresh_status.text() == "Refreshing benchmarks…"
        assert not screen.refresh_button.isEnabled()
        screen.refresh_button.click()
    finally:
        release.set()
    qtbot.waitUntil(
        lambda: (
            screen.refresh_button.isEnabled()
            and "fixture Index error" in screen.aa_status.text()
        )
    )
    assert "retained" in screen.aa_status.text()
    assert "refresh due" in screen.aa_status.text()
    assert "Kept the saved" in screen.refresh_status.text()
    assert "1. GPT-6.3" in _texts(screen)
    assert calls == ["fixture-key"]
    assert no_refresh == []


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_chart_and_table_render_at_minimum_width_with_zero_and_ties(
    env: dict[str, str],
    qtbot: QtBot,
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
    no_refresh: list[object],
    mode: str,
) -> None:
    from .test_common import assert_screen_fits  # pyrefly: ignore[missing-import]

    previous_mode = theme.current_mode()
    theme.apply(qapp, mode)
    try:
        _connections(env, "codex")
        _catalogue(
            env,
            "codex",
            models.Model("gpt-6-alpha", "Alpha", ("high", "max")),
            models.Model("gpt-6-beta", "Beta", ("max",)),
        )
        choices.set_settings({choices.BENCHMARK_SCORE_MARGIN: "0"}, env=env)
        screen = _screen(env, qtbot)
        screen.resize(576, 480)
        screen.show()
        assert not screen.chart.isVisible()
        assert screen.chart.report is not None and not screen.chart.report["points"]
        assert not screen.chart.grab().isNull()
        _index(
            env,
            monkeypatch,
            _row("GPT-6 Alpha", "high", 0, 0),
            _row("GPT-6 Alpha", "max", 0, 0),
            _row("GPT-6 Beta", "max", 0, 0),
        )
        qtbot.waitUntil(screen.chart.isVisible)
        qtbot.waitUntil(lambda: assert_screen_fits(screen))
        image = screen.chart.grab().toImage()
        assert not image.isNull()
        assert image.pixelColor(image.width() // 2, image.height() // 3) == theme.color(
            "bg-accent"
        )
        assert "1. GPT-6 Alpha" in _texts(screen)
        assert "2. GPT-6 Alpha" in _texts(screen)
        assert "3. GPT-6 Beta" in _texts(screen)
        assert screen.rank_status.text() == "Best comparable score 0 · Cutoff 0"
        assert "$0 difference" in _texts(screen)
        assert not any("of reference score" in text for text in _texts(screen))

        chart = screen.chart
        area = screen.findChild(QScrollArea)
        assert area is not None
        area.ensureWidgetVisible(chart)
        qapp.processEvents()
        labels = ["GPT-6 Alpha · high", "GPT-6 Alpha · max", "GPT-6 Beta · max"]
        qtbot.mouseMove(chart, chart._centers[0].toPoint())
        popup = widgets.tip_popup()
        qtbot.waitUntil(lambda: popup.isVisible() and popup.owner is chart)
        assert [block.splitlines()[0] for block in popup.text().split("\n\n")] == labels
        for (badge, _), setup in zip(chart._badges, labels, strict=True):
            qtbot.mouseMove(chart, badge.toPoint())
            assert popup.isVisible()
            assert popup.text().splitlines()[0] == setup
            assert "\n\n" not in popup.text()
    finally:
        theme.apply(qapp, previous_mode)
    assert no_refresh == []


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_expanded_routes_wrap_and_remain_selectable_at_minimum_width(
    env: dict[str, str],
    qtbot: QtBot,
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
    no_refresh: list[object],
    mode: str,
) -> None:
    from .test_common import assert_screen_fits  # pyrefly: ignore[missing-import]

    previous_mode = theme.current_mode()
    theme.apply(qapp, mode)
    try:
        sol_selector = f"provider<&>{'x' * 100}/openai/gpt{'_' * 85}6.2-sol"
        opus_selector = f"{'y' * 100}/anthropic/claude-opus-5.5"
        _connections(env, "claude", "opencode")
        _catalogue(env, "claude", models.Model("opus", "Opus", ("high",)))
        _catalogue(
            env,
            "opencode",
            models.Model(sol_selector, "Sol", ("high",)),
            models.Model(opus_selector, "Opus", ("high",)),
        )
        _index(
            env,
            monkeypatch,
            _row("GPT-6.2 Sol", "high", 60, 0.15),
            {
                **_row("Claude Opus 5.5", "high", 64.8, 0.35),
                "model_creator": "Anthropic",
                "configuration": "Default Fallback",
            },
        )
        screen = _screen(env, qtbot)
        screen.resize(576, 480)
        screen.show()
        with qtbot.waitActive(screen):
            screen.activateWindow()
        first, second = _route_buttons(screen)
        first.click()
        second.click()
        qtbot.waitUntil(lambda: assert_screen_fits(screen))
        assert screen.size().width() == 576
        assert _route_texts(screen) == [
            f"OpenCode · {sol_selector} @ high",
            "Claude · opus @ high (family selector)",
            f"OpenCode · {opus_selector} @ high",
        ]

        area = screen.findChild(QScrollArea)
        assert area is not None
        sol, opus = (
            edit for edit in screen.findChildren(QTextEdit) if edit.isVisible()
        )
        for details, selector, next_button in (
            (sol, sol_selector, second),
            (opus, opus_selector, screen.aa_key),
        ):
            viewport = details.viewport()
            offset = details.toPlainText().index(selector)
            start = QTextCursor(details.document())
            start.setPosition(offset)
            end = QTextCursor(details.document())
            end.setPosition(offset + len(selector))
            assert details.cursorRect(end).top() > details.cursorRect(start).top()
            assert viewport.rect().contains(details.cursorRect(start))
            assert viewport.rect().contains(details.cursorRect(end))

            area.ensureWidgetVisible(details)
            qtbot.mousePress(
                viewport,
                Qt.MouseButton.LeftButton,
                pos=details.cursorRect(start).center(),
            )
            qtbot.mouseMove(viewport, details.cursorRect(end).center())
            qtbot.mouseRelease(
                viewport,
                Qt.MouseButton.LeftButton,
                pos=details.cursorRect(end).center(),
            )
            assert details.textCursor().selectedText() == selector
            assert qapp.focusWidget() is details
            qtbot.keyClick(details, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
            assert qapp.clipboard().text() == selector
            qtbot.keyClick(details, Qt.Key.Key_Tab)
            assert qapp.focusWidget() is next_button
    finally:
        theme.apply(qapp, previous_mode)
    assert no_refresh == []


def test_cost_scale_handles_zero_and_spreads_low_costs() -> None:
    assert _scale_cost(0) == 0
    assert _scale_cost(0.125) == 0.5
    assert _scale_cost(0.25) == 1
    assert _scale_cost(0.25000001) == pytest.approx(1)
    assert _scale_cost(2) - _scale_cost(1) == pytest.approx(
        _scale_cost(10) - _scale_cost(5)
    )
    assert _scale_cost(5) / _scale_cost(26.54) == pytest.approx(0.71, abs=0.01)


@pytest.mark.parametrize(
    ("maximum", "ticks"),
    [(0, [0]), (0.99, [0]), (1, [0, 1]), (26.54, [0, 1, 2, 5, 10, 20])],
)
def test_cost_ticks_mark_actual_whole_dollars(maximum: float, ticks: list[int]) -> None:
    assert list(_whole_dollar_ticks(maximum)) == ticks


@pytest.mark.parametrize(
    ("minimum", "maximum", "plot_height", "line_height", "ticks"),
    [
        (4, 64.8, 185, 17, range(0, 71, 10)),
        (4, 64.8, 185, 19, range(0, 81, 20)),
        (4, 64.8, 332, 17, range(0, 66, 5)),
        (-4.2, 4.8, 185, 17, range(-6, 7, 2)),
        (-0.2, 0.2, 185, 17, range(-1, 2)),
        (0, 0, 185, 17, range(0, 2)),
        (20, 20, 185, 17, range(20, 22)),
        (20.25, 20.5, 185, 17, range(20, 22)),
    ],
)
def test_score_ticks_fit_the_extent_height_and_font(
    minimum: float, maximum: float, plot_height: int, line_height: int, ticks: range
) -> None:
    assert _score_ticks(minimum, maximum, plot_height, line_height) == ticks


@pytest.mark.parametrize(
    ("low", "best", "margin", "cutoff", "scores"),
    [(4, 64.8, "10", 54.8, range(0, 71, 10)), (4, 4.8, "5", -0.2, range(-1, 6))],
)
def test_chart_maps_ticks_and_exact_scores_to_the_same_scale(
    env: dict[str, str],
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    no_refresh: list[object],
    low: float,
    best: float,
    margin: str,
    cutoff: float,
    scores: range,
) -> None:
    _connections(env, "codex")
    _catalogue(env, "codex", models.Model("gpt-6.2-sol", "Sol", ("low", "high")))
    choices.set_settings({choices.BENCHMARK_SCORE_MARGIN: margin}, env=env)
    _index(
        env,
        monkeypatch,
        _row("GPT-6.2 Sol", "low", low, 0.15),
        _row("GPT-6.2 Sol", "high", best, 0.8),
    )
    chart = RecommendationChart()
    qtbot.addWidget(chart)
    chart.resize(400, chart.minimumHeight())
    chart.set_report(benchmark_recommendations.read(env))

    draw_text, draw_ellipse, fill_rect = Mock(), Mock(), Mock()
    with monkeypatch.context() as patch:
        patch.setattr(QPainter, "drawText", draw_text)
        patch.setattr(QPainter, "drawEllipse", draw_ellipse)
        patch.setattr(QPainter, "fillRect", fill_rect)
        assert not chart.grab().isNull()

    label_offset = QFontMetrics(theme.font("caption"), chart).ascent() / 2
    ticks = [
        (call.args[1], call.args[0].y() - label_offset)
        for call in draw_text.call_args_list
        if len(call.args) == 2 and call.args[1].lstrip("-").isdecimal()
    ]
    assert [text for text, _ in ticks] == [str(score) for score in scores]
    bottom, top = ticks[0][1], ticks[-1][1]
    assert top < bottom

    def expected_y(score: float) -> float:
        return top + (scores[-1] - score) / (scores[-1] - scores[0]) * (bottom - top)

    assert [y for _, y in ticks] == pytest.approx(
        [expected_y(score) for score in scores]
    )
    assert fill_rect.call_args.args[0].bottom() == pytest.approx(expected_y(cutoff))
    assert [
        call.args[0].y() for call in draw_ellipse.call_args_list if call.args[1] == 3.5
    ] == pytest.approx([expected_y(low), expected_y(best)])
    assert chart._centers == [
        call.args[0] for call in draw_ellipse.call_args_list if call.args[1] == 3.5
    ]
    assert [center for center, _ in chart._badges] == [
        call.args[0] for call in draw_ellipse.call_args_list if call.args[1] == 9
    ]
    assert no_refresh == []


@pytest.mark.parametrize("corner", [QPointF(40, 20), QPointF(40, 210)])
def test_recommendation_badges_separate_three_points_at_the_same_corner(
    corner: QPointF,
) -> None:
    plot = QRectF(40, 20, 320, 190)
    badges: list[QPointF] = []
    for _ in range(3):
        badge = _badge_position(corner, plot, badges)
        assert plot.adjusted(9, 9, -9, -9).contains(badge)
        assert all(
            abs(badge.x() - other.x()) >= 18 or abs(badge.y() - other.y()) >= 18
            for other in badges
        )
        badges.append(badge)


def test_chart_hit_groups_subpixel_chains_and_equidistant_targets() -> None:
    centers = [QPointF(x, 10) for x in (2.8, 2, 2.4, 3.3, 9.3)]
    # At double scale each link is under half a logical pixel.
    assert _chart_hit(centers[1], centers, [], 0.5) == (0, 1, 2)
    assert _chart_hit(QPointF(6.3, 10), centers, [], 0.5) == (3, 4)
    badge = QPointF(11.3, 10)
    assert _chart_hit(badge, centers, [(badge, 1)], 0.5) == (1,)
    assert _chart_hit(centers[4], centers, [(badge, 1)], 0.5) == (4,)
    assert _chart_hit(QPointF(10.3, 10), centers, [(badge, 1)], 0.5) == (1, 4)


def _hover(chart: RecommendationChart, position: QPointF) -> None:
    QApplication.sendEvent(
        chart,
        QMouseEvent(
            QEvent.Type.MouseMove,
            position,
            chart.mapToGlobal(position),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        ),
    )


def test_chart_hover_delay_switch_escape_and_data(
    env: dict[str, str], qtbot: QtBot, qapp: QApplication, comparable: list[object]
) -> None:
    widgets.install_tooltips(qapp)
    chart = RecommendationChart()
    qtbot.addWidget(chart)
    report = benchmark_recommendations.read(env)
    first, middle, last = report["points"]
    first["configuration"] = "<b>fast</b>"
    first["task_usd"] = first["score"] = 0
    first["gap"] = 64.8
    # A gray dot, an unnumbered frontier point, and a numbered recommendation.
    report["frontier"] = [middle, last]
    report["recommendations"] = [last]
    chart.set_report(report)
    chart.show()
    qtbot.waitUntil(lambda: bool(chart._centers))
    a, b, c = chart._centers
    popup = widgets.tip_popup()

    _hover(chart, b)
    assert chart._delay.isActive() and chart._delay.interval() == 300
    assert not popup.isVisible()
    pending_timer = chart._delay.timerId()
    _hover(chart, a)
    assert chart._delay.isActive() and chart._delay.timerId() != pending_timer
    assert not popup.isVisible()
    qtbot.waitUntil(popup.isVisible)
    assert popup.owner is chart
    assert popup.text().splitlines() == [
        "GPT-6.2 Sol · low · <b>fast</b>",
        "Index score: 0",
        "Gap to best: 64.8 points",
        "$0 per Index task",
        "Released 2026-06-01",
        "Codex · gpt-6.2-sol @ low",
        "OpenCode · openrouter/openai/gpt-6.2-sol @ low",
    ]
    assert popup.label.textFormat() == Qt.TextFormat.PlainText
    _hover(chart, b)
    assert "Index score: 61.2" in popup.text() and popup.isVisible()
    qtbot.keyClick(chart, Qt.Key.Key_Escape)
    _hover(chart, b + QPointF(1, 0))
    qtbot.wait(320)
    assert not popup.isVisible()
    _hover(chart, c)
    assert "Index score: 64.8" in popup.text() and popup.isVisible()
    _hover(chart, QPointF(1, 1))
    assert not popup.isVisible()
    _hover(chart, chart._badges[0][0])
    assert "Index score: 64.8" in popup.text() and popup.isVisible()
    QApplication.sendEvent(chart, QEvent(QEvent.Type.Leave))
    _hover(chart, a)
    assert not popup.isVisible()
    _hover(chart, QPointF(1, 1))
    qtbot.wait(320)
    assert not popup.isVisible()


def test_chart_hover_uses_repainted_geometry_and_ends_on_scroll_or_hide(
    env: dict[str, str], qtbot: QtBot, comparable: list[object]
) -> None:
    area = QScrollArea()
    qtbot.addWidget(area)
    content = QWidget()
    layout = QVBoxLayout(content)
    chart = RecommendationChart()
    layout.addWidget(chart)
    layout.addSpacing(400)
    area.setWidget(content)
    area.setWidgetResizable(True)
    report = benchmark_recommendations.read(env)
    chart.set_report(report)
    area.resize(400, 320)
    area.show()
    qtbot.waitUntil(lambda: bool(chart._centers))
    old = chart._centers[-1]
    popup = widgets.tip_popup()
    _hover(chart, old)
    qtbot.waitUntil(popup.isVisible)
    area.resize(600, 320)
    assert not popup.isVisible()
    qtbot.waitUntil(lambda: bool(chart._centers) and chart._centers[-1] != old)
    _hover(chart, old)
    assert not popup.isVisible()
    _hover(chart, chart._centers[-1])
    qtbot.waitUntil(popup.isVisible)
    bar = area.verticalScrollBar()
    bar.setValue(bar.maximum())
    assert not popup.isVisible()
    bar.setValue(0)
    _hover(chart, chart._centers[-1])
    qtbot.waitUntil(popup.isVisible)
    area.hide()
    assert not popup.isVisible()
    area.show()
    qtbot.waitUntil(lambda: bool(chart._centers))
    _hover(chart, chart._centers[-1])
    popup.show_for(area, "Another owner")
    chart.set_report({**report, "points": [], "recommendations": [], "frontier": []})
    qtbot.wait(320)
    assert popup.isVisible() and popup.owner is area
    popup.hide_for(area)
    _hover(chart, old)
    assert not chart._hit


def test_benchmarks_navigation_and_keyboard_order(
    env: dict[str, str],
    qtbot: QtBot,
    qapp: QApplication,
    comparable: list[object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context = _context(env, qtbot)
    window = MainWindow(context, has_tray=False, quit_app=lambda: None)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    with qtbot.waitActive(window):
        window.activateWindow()
    window.nav["menu"].click()
    team = window.screen_widget("menu")
    assert isinstance(team, MenuScreen)
    team.view_benchmarks.click()
    screen = window.screen_widget("benchmarks")
    assert isinstance(screen, BenchmarksScreen)
    _wait_for_report(screen, qtbot)
    assert window.current_key() == "benchmarks"

    widgets.install_focus_tracking(qapp)
    screen.margin.setFocus(Qt.FocusReason.TabFocusReason)
    assert widgets.focus_visible(screen.margin)
    low, high, best = _route_buttons(screen)
    assert _route_texts(screen) == []
    assert "GPT-6.2 Sol · low" in low.accessibleName()
    assert "GPT-6.2 Sol · high" in high.accessibleName()
    assert all(
        button.accessibleDescription() == "Collapsed" for button in (low, high, best)
    )
    steps: list[QWidget] = [
        screen._lead_rows[1].info,
        screen.lead_apps["all"],
        screen.lead_apps["codex"],
        screen.lead_apps["opencode"],
        screen._lead_rows[2].info,
        screen.one_per_model,
        screen.chart_info,
        low,
    ]
    for target in steps:
        qtbot.keyClick(window, Qt.Key.Key_Tab)
        assert qapp.focusWidget() is target
        assert widgets.focus_visible(target)
        if target is screen.chart_info:
            assert widgets.tip_popup().owner is target
            assert widgets.tip_popup().isVisible()
            assert "The cost axis is linear through $0.25" in target.toolTip()
            assert all("cost axis is linear" not in line for line in _texts(screen))

    low_routes = [
        "Codex · gpt-6.2-sol @ low",
        "OpenCode · openrouter/openai/gpt-6.2-sol @ low",
    ]
    qtbot.keyClick(low, Qt.Key.Key_Space)
    assert widgets.focus_visible(low)
    assert low.isChecked() and low.accessibleDescription() == "Expanded"
    assert _route_texts(screen) == low_routes

    qtbot.keyClick(window, Qt.Key.Key_Tab)
    assert qapp.focusWidget() is high
    qtbot.mouseClick(high, Qt.MouseButton.LeftButton)
    high_route = "Codex · gpt-6.2-sol @ high"
    assert high.hasFocus() and high.accessibleDescription() == "Expanded"
    assert _route_texts(screen) == [*low_routes, high_route]

    qtbot.keyClick(window, Qt.Key.Key_Backtab)
    assert widgets.focus_visible(low)
    qtbot.keyClick(low, Qt.Key.Key_Space)
    assert not low.isChecked() and low.accessibleDescription() == "Collapsed"
    assert high.isChecked() and _route_texts(screen) == [high_route]
    for target in (high, best, screen.aa_key):
        qtbot.keyClick(window, Qt.Key.Key_Tab)
        assert widgets.focus_visible(target)

    scope = screen.lead_apps["all"]
    with qtbot.waitSignal(context.settings_changed, timeout=5000):
        qtbot.mouseClick(scope, Qt.MouseButton.LeftButton)
    assert qapp.focusWidget() is scope
    assert not widgets.focus_visible(scope)
    _wait_for_report(screen, qtbot)

    window.nav["menu"].click()
    window.nav["benchmarks"].click()
    assert window.stack.currentWidget() is screen
    _connections(env)
    qtbot.waitUntil(lambda: screen.open_engines.isVisible())
    # Engines' own connection check is outside this navigation test.
    monkeypatch.setattr(context, "refresh_engines", lambda: None)
    screen.open_engines.click()
    assert window.current_key() == "engines"
    assert comparable == []
