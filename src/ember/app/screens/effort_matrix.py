"""Artificial Analysis model references by shortlisted route and effort."""

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from html import escape

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ember import benchmarks
from ember.app import icons, theme, widgets
from ember.app.screens.common import FittingRow, engine_name, label, plural
from ember.benchmark_sources import AA_URL, Observation

_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")
_SCORE = "intelligence_index"
_COST = "task_usd"
_METRICS = ((_SCORE, "Index score"), (_COST, "USD per Index task"))
_MISSING = "—"
_DETAIL_HEADINGS = (
    "Shortlisted model",
    "Tested release",
    "Effort",
    "Configuration",
    "Index score",
    "USD per Index task",
)


def _effort_order(effort: str) -> tuple[int, str, str]:
    name = effort.casefold()
    rank = _EFFORTS.index(name) if name in _EFFORTS else len(_EFFORTS)
    return rank, name, effort


@dataclass
class _Model:
    route: str
    pooled: bool
    preferred: str | None
    reference: benchmarks.ModelReference

    @property
    def app(self) -> str:
        return self.route.partition(":")[0]

    @property
    def efforts(self) -> dict[str, Observation | None]:
        return self.reference["efforts"] or {self.preferred or "": None}


def _value(observation: Observation | None, metric: str) -> float | None:
    return observation["metrics"].get(metric) if observation is not None else None


def _number(value: float | None, metric: str) -> str:
    if value is None:
        return _MISSING
    return f"{value:.4f}" if metric == _COST else f"{value:g}"


@dataclass(frozen=True)
class _Scale:
    metric: str
    low: float
    high: float

    def color(self, value: float) -> QColor:
        fraction = 1.0
        if self.high != self.low:
            if self.metric == _COST:
                # Shift each logarithm by log1p(low) before taking the ratio.
                # This keeps adjacent large prices distinguishable.
                span = math.log1p((self.high - self.low) / (1 + self.low))
                fraction = 1 - math.log1p((value - self.low) / (1 + self.low)) / span
            else:
                fraction = (value - self.low) / (self.high - self.low)
        start = theme.color("bg-accent" if self.metric == _SCORE else "bg-subtle")
        end = theme.color("text-accent" if self.metric == _SCORE else "text-secondary")

        def blend(weak: float, strong: float) -> float:
            return weak + (strong - weak) * fraction

        return QColor.fromRgbF(
            blend(start.redF(), end.redF()),
            blend(start.greenF(), end.greenF()),
            blend(start.blueF(), end.blueF()),
        )


def _scales(models: Sequence[_Model]) -> dict[str, _Scale]:
    result = {}
    for metric, _ in _METRICS:
        values = [
            v
            for model in models
            for observation in model.efforts.values()
            if (v := _value(observation, metric)) is not None
        ]
        if values:
            result[metric] = _Scale(metric, min(values), max(values))
    return result


def _threshold(field: QLineEdit) -> tuple[float | None, bool]:
    raw = field.text().strip()
    if not raw:
        return None, True
    if re.fullmatch(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", raw):
        value = float(raw)
        if math.isfinite(value):
            return value, True
    return None, False


def _passes(
    observation: Observation | None, minimum: float | None, maximum: float | None
) -> bool:
    score, cost = _value(observation, _SCORE), _value(observation, _COST)
    return (minimum is None or (score is not None and score >= minimum)) and (
        maximum is None or (cost is not None and cost <= maximum)
    )


class _NumberItem(QTableWidgetItem):
    """Compare the saved measurements and keep missing results last."""

    def __init__(self, value: float | None, metric: str) -> None:
        super().__init__(_number(value, metric))
        self.value = value

    def __lt__(self, other: QTableWidgetItem) -> bool:
        if not isinstance(other, _NumberItem):
            return super().__lt__(other)
        if self.value is None or other.value is None:
            table = self.tableWidget()
            assert table is not None
            descending = table.horizontalHeader().sortIndicatorOrder() == (
                Qt.SortOrder.DescendingOrder
            )
            if descending:
                return self.value is None and other.value is not None
            return self.value is not None and other.value is None
        return self.value < other.value


def _table(name: str, headings: tuple[str, ...]) -> QTableWidget:
    table = QTableWidget(0, len(headings))
    table.setAccessibleName(name)
    table.setHorizontalHeaderLabels(headings)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setTabKeyNavigation(False)
    table.setWordWrap(False)
    table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    table.verticalHeader().hide()
    table.horizontalHeader().setSectionResizeMode(
        QHeaderView.ResizeMode.ResizeToContents
    )
    return table


def _field(name: str) -> QLineEdit:
    field = QLineEdit()
    field.setAccessibleName(name)
    field.setPlaceholderText(name)
    field.setProperty("scale", "sm")
    return field


class EffortMatrixDialog(QDialog):
    """Explore the saved Intelligence Index for each shortlisted app route."""

    def __init__(
        self, report: benchmarks.Report, parent: QWidget | None = None
    ) -> None:
        """Open the score heatmap over the supplied report."""
        super().__init__(parent)
        self.setWindowTitle("Artificial Analysis effort matrix")
        available = (
            parent.window().size()
            if parent
            else self.screen().availableGeometry().size()
        )
        self.resize(QSize(900, 560).boundedTo(available))
        self._models = [
            _Model(route, pooled, worker["effort"], ref)
            for pooled, workers in (
                (True, report["workers"]),
                (False, report["other_shortlisted_workers"]),
            )
            for route, worker in workers.items()
            if (ref := worker.get("model_reference")) is not None
        ]
        self._efforts = sorted(
            {effort for model in self._models for effort in model.efforts if effort},
            key=_effort_order,
        )
        self._scales = _scales(self._models)
        layout = QVBoxLayout(self)
        margin = theme.SPACE[3]
        layout.setContentsMargins(margin, margin, margin, margin)
        layout.setSpacing(theme.SPACE[1])
        source = next(
            (s for s in report["sources"].values() if s["url"] == AA_URL), None
        )
        if self._models:
            source = report["sources"].get(self._models[0].reference["source"], source)
        edition = (
            f" · Edition {escape(source['edition'])}"
            if source and source["edition"]
            else ""
        )
        title = label(
            f'<a href="{AA_URL}">Artificial Analysis Intelligence Index</a>{edition}'
        )
        title.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        title.setOpenExternalLinks(True)
        title.setFont(theme.font("heading"))
        layout.addWidget(title)
        layout.addWidget(
            label(
                "Model-level references. Fixed Team choices use the preferred effort. "
                "Automatic choices use models in the Routing pool.",
                "secondary",
            )
        )
        if any(
            not model.reference["effort_catalog_available"] for model in self._models
        ):
            layout.addWidget(
                label(
                    "Some effort lists are missing. Refresh model lists in Engines.",
                    "secondary",
                )
            )
        self.view = widgets.Segmented((("heatmap", "Heatmap"), ("table", "Table")))
        self.view.setAccessibleName("Matrix view")
        self.metric_choice = widgets.Segmented(_METRICS)
        self.metric_choice.setAccessibleName("Heatmap metric")
        modes = FittingRow((self.view, self.metric_choice))
        modes.box.addStretch(1)
        layout.addWidget(modes)
        self._add_filters(layout)

        self.legend = label("", "secondary")
        layout.addWidget(self.legend)
        self.heatmap = _table("Effort heatmap", ("Shortlisted model", *self._efforts))
        # Start with room for effort columns while allowing longer routes to be read.
        self.heatmap.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Interactive
        )
        self.heatmap.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.details = _table(
            "Model references by release and effort", _DETAIL_HEADINGS
        )
        self.details.horizontalHeader().setSortIndicator(0, Qt.SortOrder.AscendingOrder)
        layout.addWidget(self.heatmap, 1)
        layout.addWidget(self.details, 1)
        footer = QHBoxLayout()
        self.count = label("", "secondary")
        footer.addWidget(self.count, 1)
        close = widgets.button("Close", size="sm")
        close.clicked.connect(self.accept)
        footer.addWidget(close)
        layout.addLayout(footer)

        self.view.changed.connect(self._refresh)
        self.metric_choice.changed.connect(self._refresh)
        theme.signals.changed.connect(self._apply_theme)
        self._apply_theme()
        self.heatmap.resizeColumnToContents(0)
        self.heatmap.setColumnWidth(0, min(self.heatmap.columnWidth(0), 280))

    def _add_filters(self, layout: QVBoxLayout) -> None:
        self.search = _field("Search app, model or tested release")
        self.search.setClearButtonEnabled(True)
        self.app = widgets.Picker()
        self.app.setAccessibleName("Filter by app")
        self.app.setProperty("scale", "sm")
        self.app.add_option("All apps", None)
        for app in sorted({model.app for model in self._models}):
            self.app.add_option(engine_name(app), app)
        row = QHBoxLayout()
        row.addWidget(self.search, 1)
        row.addWidget(self.app)
        layout.addLayout(row)

        actions = QHBoxLayout()
        self.pool = widgets.Switch()
        self.pool.setAccessibleName("Routing pool only")
        actions.addWidget(self.pool)
        actions.addWidget(label("Routing pool only", wrap=False))
        actions.addStretch(1)
        self.more = widgets.button("More filters", size="sm")
        self.more.setCheckable(True)
        actions.addWidget(self.more)
        self.clear = widgets.button("Clear filters", "ghost", size="sm")
        self.clear.clicked.connect(self._clear)
        actions.addWidget(self.clear)
        layout.addLayout(actions)

        self.limits = QWidget()
        fields = QHBoxLayout(self.limits)
        fields.setContentsMargins(0, 0, 0, 0)
        self.minimum = _field("Minimum score")
        self.maximum = _field("Maximum cost")
        for field in (self.minimum, self.maximum):
            caption = label(field.accessibleName(), wrap=False)
            caption.setBuddy(field)
            field.setPlaceholderText("Any")
            fields.addWidget(caption)
            fields.addWidget(field, 1)
        layout.addWidget(self.limits)
        self.validation = label()
        layout.addWidget(self.validation)
        self.more.toggled.connect(self._toggle_limits)
        self._toggle_limits()
        for field in (self.search, self.minimum, self.maximum):
            field.textChanged.connect(self._refresh)
        self.app.currentIndexChanged.connect(self._refresh)
        self.pool.toggled.connect(self._refresh)

    def _toggle_limits(self) -> None:
        expanded = self.more.isChecked()
        self.limits.setVisible(expanded)
        self.more.setAccessibleDescription("Expanded" if expanded else "Collapsed")
        name = "chevron-down" if expanded else "chevron-right"
        widgets.set_icon(self.more, icons.icon(name, theme.color("text-secondary"), 16))

    def _clear(self) -> None:
        self.search.clear()
        self.app.setCurrentIndex(0)
        self.pool.setChecked(False)
        self.minimum.clear()
        self.maximum.clear()

    def _apply_theme(self) -> None:
        self._toggle_limits()
        self.validation.setStyleSheet(f"color: {theme.hex_value('danger-text')}")
        highlight = theme.color("fill-primary")
        foreground = theme.readable(theme.color("on-primary"), highlight)
        for table in (self.details, self.heatmap):
            table.setStyleSheet(
                f"QTableWidget {{border: 1px solid {theme.hex_value('border')}; "
                f"gridline-color: {theme.hex_value('border')}; "
                f"selection-background-color: {highlight.name()}; "
                f"selection-color: {foreground.name()};}} "
                "QTableWidget[keyfocus='true']:focus {"
                f"border: 2px solid {theme.hex_value('focus-ring')};}}"
            )
        self._refresh()

    def _refresh(self) -> None:
        heatmap = self.view.value() == "heatmap"
        self.metric_choice.setVisible(heatmap)
        self.heatmap.setVisible(heatmap)
        self.details.setVisible(not heatmap)
        metric = self.metric_choice.value()
        scale = self._scales.get(metric)
        minimum, score_valid = _threshold(self.minimum)
        maximum, cost_valid = _threshold(self.maximum)
        invalid = [
            field.accessibleName()
            for field, valid in (
                (self.minimum, score_valid),
                (self.maximum, cost_valid),
            )
            if not valid
        ]
        self.validation.setText(
            f"Enter a nonnegative decimal number for {' and '.join(invalid).lower()}."
            if invalid
            else ""
        )
        self.validation.setVisible(bool(invalid))
        self._set_legend(scale, minimum is not None or maximum is not None)
        self.legend.setVisible(heatmap)

        query = self.search.text().strip().casefold()
        app = self.app.value()
        table = self.heatmap if heatmap else self.details
        table.setSortingEnabled(False)
        table.setRowCount(0)
        count = 0
        for model in self._models:
            if app is not None and model.app != app:
                continue
            if self.pool.isChecked() and not model.pooled:
                continue
            if not any(
                query in text.casefold()
                for text in (
                    model.route,
                    engine_name(model.app),
                    model.reference["model"] or "",
                )
            ):
                continue
            passing = {
                effort
                for effort, observation in model.efforts.items()
                if _passes(observation, minimum, maximum)
            }
            if not passing:
                continue
            count += 1
            if heatmap:
                self._heat_row(model, passing, scale)
            else:
                self._detail_rows(model, passing)
        table.setSortingEnabled(not heatmap)
        result = plural(count, "model")
        if not count:
            result += " · No matching references"
        elif not heatmap:
            result += f" · {plural(table.rowCount(), 'row')}"
        self.count.setText(result)

    def _set_legend(self, scale: _Scale | None, filtering: bool) -> None:
        if scale is None:
            self.legend.setText("No measurements for this metric.")
            return
        cost = scale.metric == _COST
        weak, strong = (scale.high, scale.low) if cost else (scale.low, scale.high)
        swatches = []
        for value in (weak, strong):
            background = scale.color(value)
            ink = theme.readable(theme.color("text-primary"), background)
            swatches.append(
                f'<span style="background-color:{background.name()};'
                f'color:{ink.name()}">'
                f"&nbsp;{_number(value, scale.metric)}&nbsp;</span>"
            )
        description = (
            "Lower cost is stronger · logarithmic scale"
            if cost
            else "Higher score is stronger · linear spacing"
        )
        text = f"{' → '.join(swatches)} &nbsp; {description}"
        if filtering:
            text += " · Unshaded numbers are outside filters."
        self.legend.setText(text)

    def _heat_row(self, model: _Model, passing: set[str], scale: _Scale | None) -> None:
        row = self.heatmap.rowCount()
        self.heatmap.insertRow(row)
        self.heatmap.setItem(row, 0, QTableWidgetItem(model.route))
        metric = self.metric_choice.value()
        for col, effort in enumerate(self._efforts, 1):
            value = _value(model.efforts.get(effort), metric)
            text = _number(value, metric)
            if effort == model.preferred:
                text += " (preferred)"
            item = QTableWidgetItem(text)
            if scale is not None and value is not None and effort in passing:
                background = scale.color(value)
                item.setBackground(background)
                item.setForeground(
                    theme.readable(theme.color("text-primary"), background)
                )
            else:
                item.setForeground(theme.color("text-muted"))
                if effort in model.efforts and effort not in passing:
                    item.setData(
                        Qt.ItemDataRole.AccessibleDescriptionRole, "Outside filters"
                    )
            self.heatmap.setItem(row, col, item)

    def _detail_rows(self, model: _Model, passing: set[str]) -> None:
        for effort in sorted(passing, key=_effort_order):
            observation = model.efforts[effort]
            configuration = observation.get("configuration") if observation else None
            row = self.details.rowCount()
            self.details.insertRow(row)
            for col, text in enumerate(
                (
                    model.route,
                    model.reference["model"] or _MISSING,
                    f"{effort} (preferred)"
                    if effort == model.preferred
                    else effort or _MISSING,
                    configuration or _MISSING,
                )
            ):
                self.details.setItem(row, col, QTableWidgetItem(text))
            for col, (metric, _) in enumerate(_METRICS, 4):
                self.details.setItem(
                    row, col, _NumberItem(_value(observation, metric), metric)
                )
