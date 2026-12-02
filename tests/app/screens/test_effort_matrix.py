import math

import pytest
from PySide6.QtCore import QPoint, QSize, Qt
from PySide6.QtWidgets import QApplication, QLabel, QTableWidget, QTableWidgetItem
from pytestqt.qtbot import QtBot

from ember import benchmarks
from ember.app import theme, widgets
from ember.app.screens.effort_matrix import EffortMatrixDialog
from ember.benchmark_sources import AA_URL, Observation

POOL_ROUTE = "codex:alias"
OTHER_ROUTE = "opencode:provider/" + "long-route-name/" * 8 + "selector"
SOURCE = "artificial-analysis-intelligence-index-5.0"


def _observation(effort: str, score: float | None, cost: float | None) -> Observation:
    metrics = {}
    if score is not None:
        metrics["intelligence_index"] = score
    if cost is not None:
        metrics["task_usd"] = cost
    return Observation(
        model="Shared release",
        harness=None,
        effort=effort,
        metrics=metrics,
        configuration=f"{effort} configuration",
    )


def _worker(
    efforts: dict[str, Observation | None],
    preferred: str | None = None,
    release: str | None = "Shared release",
    catalogue: bool = True,
) -> benchmarks.WorkerEvidence:
    return benchmarks.WorkerEvidence(
        effort=preferred,
        shortlisted=True,
        speed=None,
        supported_efforts=tuple(efforts) if catalogue else None,
        matches={},
        matches_by_effort={},
        related={},
        missing={},
        model_reference=benchmarks.ModelReference(
            source=SOURCE,
            model=release,
            effort_catalog_available=catalogue,
            efforts=efforts,
        ),
    )


@pytest.fixture
def report() -> benchmarks.Report:
    return benchmarks.Report(
        status="ok",
        summary="Saved results",
        sources={
            SOURCE: benchmarks.SourceStatus(
                title="Artificial Analysis Intelligence Index",
                edition="5.0",
                url=AA_URL,
                publisher="Artificial Analysis",
                pricing_basis=None,
                metrics={},
                checked_at=0,
                revision=None,
                stale=False,
                result="ok",
                error=None,
            )
        },
        workers={
            POOL_ROUTE: _worker(
                {
                    "high": _observation("high", 90, 10),
                    "medium": _observation("medium", 50, 1),
                    "low": _observation("low", 0, 0),
                    "adaptive": _observation("adaptive", 12, None),
                    "minimal": _observation("minimal", None, 2),
                },
                "medium",
            ),
        },
        other_shortlisted_workers={
            OTHER_ROUTE: _worker({"low": _observation("low", 0, 0), "default": None}),
            "claude:unknown": _worker({}, release=None, catalogue=False),
        },
    )


def _open(report: benchmarks.Report, qtbot: QtBot) -> EffortMatrixDialog:
    dialog = EffortMatrixDialog(report)
    qtbot.addWidget(dialog)
    dialog.show()
    return dialog


def _item(table: QTableWidget, row: int, col: int) -> QTableWidgetItem:
    item = table.item(row, col)
    assert item is not None
    return item


def _column(table: QTableWidget, col: int) -> list[str]:
    return [_item(table, row, col).text() for row in range(table.rowCount())]


def test_routes_effort_order_and_keyboard_details(
    report: benchmarks.Report, qtbot: QtBot
) -> None:
    efforts = report["workers"][POOL_ROUTE]["model_reference"]["efforts"]
    efforts.update(dict.fromkeys(("z-custom", "ultra", "xhigh", "max", "none")))
    dialog = _open(report, qtbot)
    heat = dialog.heatmap
    assert heat.isVisible() and dialog.count.text() == "3 models"
    assert [
        heat.model().headerData(i, Qt.Orientation.Horizontal)
        for i in range(heat.columnCount())
    ] == [
        "Shortlisted model",
        "none",
        "minimal",
        "low",
        "medium",
        "high",
        "xhigh",
        "max",
        "ultra",
        "adaptive",
        "default",
        "z-custom",
    ]
    assert _column(heat, 0) == [POOL_ROUTE, OTHER_ROUTE, "claude:unknown"]
    assert _column(heat, 4) == ["50 (preferred)", "—", "—"]
    assert _column(heat, 3) == ["0", "0", "—"]
    assert any("Edition 5.0" in line.text() for line in dialog.findChildren(QLabel))
    dialog.view.buttons()[0].setFocus()
    qtbot.keyClick(dialog.view.buttons()[0], Qt.Key.Key_Right)
    table = dialog.details
    assert table.isVisible()
    table.setFocus(Qt.FocusReason.TabFocusReason)
    rows = list(zip(*(_column(table, col) for col in range(6)), strict=True))
    row = rows.index(
        (
            POOL_ROUTE,
            "Shared release",
            "medium (preferred)",
            "medium configuration",
            "50",
            "1.0000",
        )
    )
    table.setCurrentCell(row, 1)
    qtbot.keyClick(table, Qt.Key.Key_Right)
    qtbot.keyClick(table, Qt.Key.Key_Right)
    assert table.currentColumn() == 3
    assert ("claude:unknown", "—", "—", "—", "—", "—") in rows
    assert (OTHER_ROUTE, "Shared release", "default", "—", "—", "—") in rows


def test_filters_preserve_scale_and_require_one_passing_pair(
    qtbot: QtBot, report: benchmarks.Report
) -> None:
    dialog = _open(report, qtbot)
    heat = dialog.heatmap
    original = _item(heat, 0, 3).background().color()
    dialog.metric_choice.buttons()[1].click()
    cost_color = _item(heat, 0, 3).background().color()
    dialog.metric_choice.buttons()[0].click()
    for search, expected in (("RELease", 2), ("CoDeX", 1), ("LECTo", 1)):
        dialog.search.setText(search)
        assert heat.rowCount() == expected
    dialog.search.setText("RELease")
    assert dialog.app.set_value("opencode")
    assert _column(heat, 0) == [OTHER_ROUTE]
    dialog.pool.click()
    assert heat.rowCount() == 0
    assert dialog.app.set_value("codex")
    dialog.more.click()
    dialog.minimum.setText(" 50 ")
    dialog.maximum.setText("1.")
    assert _column(heat, 0) == [POOL_ROUTE]
    assert _item(heat, 0, 3).background().color() == original
    excluded = _item(heat, 0, 4)
    assert excluded.text() == "90"
    assert excluded.background().style() == Qt.BrushStyle.NoBrush
    assert excluded.data(Qt.ItemDataRole.AccessibleDescriptionRole) == "Outside filters"
    assert excluded.foreground().color() == theme.color("text-muted")
    dialog.metric_choice.buttons()[1].click()
    assert _item(heat, 0, 3).background().color() == cost_color
    assert _item(heat, 0, 4).text() == "10.0000"
    assert _item(heat, 0, 2).text() == "0.0000"
    assert _item(heat, 0, 5).text() == "—"
    dialog.view.buttons()[1].click()
    assert _column(dialog.details, 2) == ["medium (preferred)"]
    dialog.view.buttons()[0].click()
    assert _item(heat, 0, 3).text() == "1.0000 (preferred)"
    dialog.minimum.setText("89")
    assert heat.rowCount() == 0 and "0 models" in dialog.count.text()
    dialog.clear.click()
    assert not dialog.pool.isChecked() and dialog.app.value() is None
    assert not (dialog.minimum.text() or dialog.maximum.text() or dialog.search.text())
    assert heat.rowCount() == 3


def test_independent_thresholds_validation_and_zero(
    qtbot: QtBot, report: benchmarks.Report
) -> None:
    dialog = _open(report, qtbot)
    dialog.view.buttons()[1].click()
    dialog.more.click()
    dialog.maximum.setText("2")
    dialog.minimum.setText("  ")
    assert dialog.validation.isHidden()
    table = dialog.details
    assert _column(table, 2) == ["minimal", "low", "medium (preferred)", "low"]
    for invalid in ("-1", "+1", "2e0", "0,5", "nan", "inf", ".", "9" * 320):
        dialog.minimum.setText(invalid)
        assert dialog.validation.isVisible()
        assert "minimum score" in dialog.validation.text()
        assert table.rowCount() == 4
    dialog.minimum.setText("0")
    dialog.maximum.setText("wrong")
    assert "maximum cost" in dialog.validation.text()
    assert set(_column(table, 2)) == {"low", "medium (preferred)", "high", "adaptive"}
    dialog.maximum.setText(" .0 ")
    assert _column(table, 2) == ["low", "low"]
    assert dialog.validation.isHidden()
    dialog.minimum.clear()
    dialog.maximum.clear()
    assert "claude:unknown" in _column(table, 0)


@pytest.mark.parametrize("column", (4, 5))
def test_detail_sort_uses_full_numbers_and_puts_missing_last(
    qtbot: QtBot, report: benchmarks.Report, column: int
) -> None:
    efforts = report["workers"][POOL_ROUTE]["model_reference"]["efforts"]
    # These two rows have identical displayed numbers and different saved numbers.
    efforts["precise"] = _observation("precise", 50.0000000000003, 1.00000000000003)
    dialog = _open(report, qtbot)
    dialog.view.buttons()[1].click()
    table = dialog.details
    for order in (Qt.SortOrder.DescendingOrder, Qt.SortOrder.AscendingOrder):
        table.sortItems(column, order)
        texts = _column(table, column)
        measured = [float(t) for t in texts if t != "—"]
        assert measured == sorted(
            measured, reverse=order == Qt.SortOrder.DescendingOrder
        )
        assert texts[len(measured) :] == ["—"] * (len(texts) - len(measured))
        names = _column(table, 2)
        assert (names.index("precise") < names.index("medium (preferred)")) == (
            order == Qt.SortOrder.DescendingOrder
        )


def test_empty_and_equal_scales(qtbot: QtBot, report: benchmarks.Report) -> None:
    report["workers"].clear()
    report["other_shortlisted_workers"].clear()
    dialog = _open(report, qtbot)
    assert dialog.heatmap.rowCount() == 0
    assert "No measurements" in dialog.legend.text()
    dialog.view.buttons()[1].click()
    assert dialog.details.rowCount() == 0
    report["workers"]["codex:only"] = _worker(
        {"low": _observation("low", 0, 2), "high": _observation("high", 0, None)}
    )
    equal = _open(report, qtbot)
    assert _item(equal.heatmap, 0, 1).background().color() == theme.color("text-accent")
    assert _item(equal.heatmap, 0, 2).background().color() == theme.color("text-accent")
    equal.metric_choice.buttons()[1].click()
    assert _item(equal.heatmap, 0, 1).background().color() == theme.color(
        "text-secondary"
    )
    assert _item(equal.heatmap, 0, 2).background().style() == Qt.BrushStyle.NoBrush


@pytest.mark.parametrize("size", (QSize(640, 480), QSize(1100, 720)))
def test_theme_scales_focus_and_open_filters_fit(
    qapp: QApplication, qtbot: QtBot, report: benchmarks.Report, size: QSize
) -> None:
    original = theme.current_mode()
    dialog = _open(report, qtbot)
    widgets.install_focus_tracking(qapp)
    dialog.resize(size)
    dialog.more.click()
    dialog.minimum.setText("bad")
    try:
        for mode in ("dark", "light"):
            theme.apply(qapp, mode)
            qtbot.waitUntil(lambda: dialog.validation.isVisible())
            dialog.app.showPopup()
            qtbot.waitUntil(dialog.app.view().isVisible)
            dialog.app.hidePopup()
            with qtbot.waitActive(dialog):
                dialog.activateWindow()
            dialog.minimum.setFocus(Qt.FocusReason.TabFocusReason)
            qtbot.waitUntil(lambda: widgets.focus_visible(dialog.minimum))
            assert dialog.size() == size
            assert theme.hex_value("danger-text") in dialog.validation.styleSheet()
            for control in (
                dialog.app,
                dialog.more,
                dialog.clear,
                dialog.pool,
                dialog.minimum,
                dialog.maximum,
            ):
                assert dialog.rect().contains(control.mapTo(dialog, QPoint(0, 0)))
                assert dialog.rect().contains(
                    control.mapTo(dialog, control.rect().bottomRight())
                )
            heat = dialog.heatmap
            # A long selector leaves room for measurements at either size.
            assert heat.columnViewportPosition(2) < heat.viewport().width()
            if size.width() == 640:
                assert heat.horizontalScrollBar().maximum() > 0
            assert heat.viewport().height() > heat.rowHeight(0)
            for choice, fraction, start, end in (
                (0, 50 / 90, "bg-accent", "text-accent"),
                (1, 1 - math.log1p(1) / math.log1p(10), "bg-subtle", "text-secondary"),
            ):
                dialog.metric_choice.buttons()[choice].click()
                cell = _item(heat, 0, 3)
                bg = cell.background().color()
                assert theme.contrast(cell.foreground().color(), bg) >= 4.5
                weak, strong = theme.color(start), theme.color(end)
                assert bg.redF() == pytest.approx(
                    weak.redF() + fraction * (strong.redF() - weak.redF()), abs=0.0001
                )
                assert _item(heat, 0, 2).background().color() == (
                    strong if choice else weak
                )
                assert ("logarithmic" if choice else "linear") in dialog.legend.text()
            heat.setCurrentCell(0, 3)
            heat.setFocus(Qt.FocusReason.TabFocusReason)
            assert widgets.focus_visible(heat)
            assert _item(heat, 0, 3).isSelected()
    finally:
        theme.apply(qapp, original)
