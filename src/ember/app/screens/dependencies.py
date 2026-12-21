"""The Dependencies screen (design J2, K).

One tile per component of the last dependency report, in three groups:
Engines and apps, System tools, Ember's libraries. Each tile shows the
component's status, its installed and newest versions, and the update or
install command when there is one, which runs only after the Run this
command? dialog. OpenCode Desktop downloads and installs each require confirmation.
Opening the screen shows the last report. Check now reads installed versions,
newest versions when due and the OpenCode release after a stale offer.
"""

from functools import partial
from threading import Event
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import (
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from ember import deps, opencode_download
from ember.app import icons, theme, updater, widgets
from ember.app.opencode_install import DesktopInstall
from ember.app.screens.common import (
    SCREEN_MARGIN,
    SCREEN_SPACING,
    discard,
    fitting_columns,
    inline,
    label,
    plural,
    screen_header,
    scroll_area,
    scroll_column,
    when,
)

if TYPE_CHECKING:
    from ember.app.context import AppContext

GROUP_TITLES = (
    ("apps", "Engines and apps"),
    ("system", "System tools"),
    ("libraries", "Ember's libraries"),
)
"""Each group's key and heading, in screen order."""

STATUS_ORDER = (
    deps.UPDATE_AVAILABLE,
    deps.MISSING,
    deps.CHECK_FAILED,
    deps.NEWER_UPSTREAM,
    deps.CURRENT,
)
"""The order of tiles within a group, before their labels."""

BADGES = {
    deps.UPDATE_AVAILABLE: ("Update", "info"),
    deps.MISSING: ("Missing", "warning"),
    deps.CHECK_FAILED: ("Check failed", "danger"),
    deps.NEWER_UPSTREAM: ("Newer upstream", "neutral"),
    deps.CURRENT: ("Current", "success"),
}
"""Each status's badge word and tone."""

COLUMNS = 3
"""The most tile columns; fewer are used when three do not fit."""

GAP = 16
"""Pixels between tiles."""
"""Tiles per row within a group."""

NOT_READ = "Not read"
"""Shown in place of a version that was not read."""


def subtitle(report: deps.DepsReport, now: float | None = None) -> str:
    """Return the screen's subtitle for a report.

    Args:
        report: The dependency report.
        now: The current time in seconds since the epoch; `None` reads it.

    Returns:
        What needs the owner, then when newest versions were read, for
        example "3 updates available. Newest versions read today 08:12."
    """
    statuses = [item.status for item in report.components]
    parts = [
        plural(count, one, many)
        for count, one, many in (
            (
                statuses.count(deps.UPDATE_AVAILABLE),
                "update available",
                "updates available",
            ),
            (statuses.count(deps.MISSING), "item missing", "items missing"),
            (statuses.count(deps.CHECK_FAILED), "check failed", "checks failed"),
        )
        if count
    ]
    if not parts:
        summary = (
            "No updates to apply."
            if deps.NEWER_UPSTREAM in statuses
            else "Everything is current."
        )
    elif len(parts) == 1:
        summary = f"{parts[0]}."
    else:
        summary = f"{', '.join(parts[:-1])} and {parts[-1]}."
    if report.components and all(
        item.newest_kind == "none" for item in report.components
    ):
        return summary
    oldest = report.oldest_newest_read()
    if oldest is None:
        read = "Newest versions not read yet."
    else:
        stamp = inline(when(oldest, now))
        if report.newest_read_complete():
            read = f"Newest versions read {stamp}."
        else:
            read = f"Some newest versions not read; the others read {stamp}."
    return f"{summary} {read}"


def ordered(
    report: deps.DepsReport,
) -> list[tuple[str, str, list[deps.Component]]]:
    """Return the report's components by group, in screen order.

    Args:
        report: The dependency report.

    Returns:
        `(group key, heading, components)` for each group that has a
        component; within a group, by status (update available, missing,
        check failed, newer upstream, current), then by label.
    """
    result = []
    for key, title in GROUP_TITLES:
        items = sorted(
            (item for item in report.components if item.group == key),
            key=lambda item: (
                STATUS_ORDER.index(item.status)
                if item.status in STATUS_ORDER
                else len(STATUS_ORDER),
                item.label.casefold(),
            ),
        )
        if items:
            result.append((key, title, items))
    return result


def versions_line(item: deps.Component) -> str:
    """Return a tile's version line.

    Args:
        item: The component.

    Returns:
        "Installed <v> · Newest <v>", with "Not read" for a version that was
        not read; a missing component shows only its newest version, when
        one was read. A bundled library's newer release is labeled "Upstream".
        A skill shows its link state.
    """
    if item.installed_kind == "skill":
        return item.link_state or NOT_READ
    newest = item.newest or NOT_READ
    if item.status == deps.MISSING:
        return "" if item.newest is None else f"Newest {newest}"
    newest_label = "Upstream" if item.status == deps.NEWER_UPSTREAM else "Newest"
    return f"Installed {item.installed or NOT_READ} · {newest_label} {newest}"


class _PackageDialog(QDialog):
    """Confirm the freshly checked OpenCode Desktop release."""

    def __init__(
        self, offer: opencode_download.Offer, parent: QWidget, action: str, advice: str
    ) -> None:
        """Show the package source and verification details."""
        super().__init__(parent)
        self.setWindowTitle(f"{action} OpenCode Desktop + CLI?")
        body = QVBoxLayout(self)
        body.setContentsMargins(24, 24, 24, 24)
        body.setSpacing(16)
        title = label(f"OpenCode Desktop + CLI   {offer.installed} → {offer.version}")
        title.setFont(theme.font("title"))
        body.addWidget(title)
        details = label(
            f"Official GitHub release\n{offer.url}\n\nSize   {offer.size:,} bytes\n"
            f"SHA-256\n{offer.sha256}"
        )
        details.setTextFormat(Qt.TextFormat.PlainText)
        details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body.addWidget(details)
        body.addWidget(label(advice))
        row = QHBoxLayout()
        row.addStretch()
        cancel = widgets.button("Cancel")
        cancel.clicked.connect(self.reject)
        confirm = widgets.button(action, "primary")
        confirm.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(confirm)
        body.addLayout(row)
        cancel.setDefault(True)
        cancel.setFocus()


class DownloadDialog(_PackageDialog):
    """Request permission to download only."""

    def __init__(self, offer: opencode_download.Offer, parent: QWidget) -> None:
        """Show the download action."""
        super().__init__(
            offer,
            parent,
            "Download",
            "Ember will download and verify the package. Installation is separate.",
        )


class InstallDialog(_PackageDialog):
    """Request permission for one local package installation."""

    def __init__(self, offer: opencode_download.Offer, parent: QWidget) -> None:
        """Explain local package trust and system authorization."""
        super().__init__(
            offer,
            parent,
            "Install",
            "Save your work and quit OpenCode Desktop before installing. "
            "Restart Desktop yourself after the update.\n\n"
            "This local .deb is not authenticated by apt. Its SHA-256 matches "
            "GitHub metadata. Install only if you trust this source. "
            "PackageKit may ask for system authentication through Polkit.",
        )


class DependencyTile(widgets.Card):
    """One component: label, status badge, versions, and command or note."""

    def __init__(self, item: deps.Component, context: AppContext) -> None:
        """Create the tile.

        Args:
            item: The component.
            context: The app's shared state and actions.
        """
        super().__init__()
        self.item = item
        self.context = context
        self.setAccessibleName(item.label)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.label = QLabel(item.label)
        self.label.setFont(theme.font("label"))
        word, tone = BADGES.get(item.status, (item.status, "neutral"))
        self.badge = widgets.Badge(word, tone)
        head.addWidget(self.label, 1)
        head.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(head)
        self.versions = label(versions_line(item), "secondary")
        layout.addWidget(self.versions)
        self.versions.setVisible(bool(self.versions.text()))
        self.error = label(item.error or "", "muted")
        self.error.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.error)
        self.error.setVisible(bool(item.error) and item.error != item.link_state)
        self.resolved_path = label(item.resolved_path or "", "muted")
        self.resolved_path.setFont(theme.font("code"))
        self.resolved_path.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.resolved_path)
        self.resolved_path.setVisible(item.show_path)
        self.command: widgets.CommandLine | None = None
        self.note: QLabel | None = None
        if item.command is not None:
            self.command = widgets.CommandLine(item.command)
            self.command.run_requested.connect(self._run)
            layout.addWidget(self.command)
        if item.note:
            self.note = label(item.note, "secondary")
            self.note.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
            layout.addWidget(self.note)
        self.download = None
        if item.download_available:
            self.download = widgets.button("Download and verify…")
            layout.addWidget(self.download)
        layout.addStretch(1)

    def _run(self, command: str) -> None:
        if self.item.id == "opencode":
            self.context.run_command(self, command, dependency=self.item)
        else:
            self.context.run_command(self, command)


class DependenciesScreen(QWidget):
    """The Dependencies screen: the installed and newest version of each component."""

    TITLE = "Dependencies"

    def __init__(self, context: AppContext) -> None:
        """Create the screen; it reads nothing until shown.

        Args:
            context: The app's shared state and actions.
        """
        super().__init__()
        self.context = context
        self.tiles: dict[str, DependencyTile] = {}
        self.grids: list[tuple[QGridLayout, list[DependencyTile]]] = []
        self.columns = COLUMNS
        self._checking = False
        self._dirty = True
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SCREEN_SPACING)
        self.fixed_box = QHBoxLayout()
        self.fixed_box.setContentsMargins(0, 0, 0, 0)
        self.fixed = QWidget()
        self.fixed.setMaximumWidth(theme.CONTENT_MAX_WIDTH + 2 * SCREEN_MARGIN)
        self.fixed_box.addStretch(0)
        self.fixed_box.addWidget(self.fixed, 1)
        self.fixed_box.addStretch(0)
        fixed = QVBoxLayout(self.fixed)
        fixed.setContentsMargins(SCREEN_MARGIN, SCREEN_MARGIN, SCREEN_MARGIN, 0)
        fixed.setSpacing(SCREEN_SPACING)
        layout.addLayout(self.fixed_box)

        self.spinner = widgets.Spinner(16)
        self.checking_label = label("Checking versions", "secondary", wrap=False)
        self.spinner.setAccessibleName(self.checking_label.text())
        self.spinner.hide()
        self.checking_label.hide()
        self.check_button = widgets.button("Check now", "secondary")
        self.check_button.setAccessibleName("Check now")
        self.check_button.clicked.connect(self.check_now)
        self.subtitle = screen_header(
            fixed,
            self.TITLE,
            trailing=(self.spinner, self.checking_label, self.check_button),
        )

        self.alert_area = QVBoxLayout()
        self.alert_area.setContentsMargins(0, 0, 0, 0)
        self.alert: widgets.Alert | None = None
        fixed.addLayout(self.alert_area)

        self._cancel: Event | None = None
        self._download_item: deps.Component | None = None
        self._offer_matches = False
        self._stale_offer = False
        self._stopping = False
        self._verified: opencode_download.Verified | None = None
        self._install: DesktopInstall | None = None
        self._transport = updater.QtPackageKit(self)
        self.download_status = label()
        self.download_status.setTextFormat(Qt.TextFormat.PlainText)
        self.download_status.hide()
        self.cancel_download = widgets.button("Cancel download")
        self.cancel_download.clicked.connect(self._cancel_download)
        self.cancel_download.hide()
        row = QHBoxLayout()
        row.addWidget(self.download_status, 1)
        row.addWidget(self.cancel_download)
        self.install_button = widgets.button("Install verified update…")
        self.install_button.clicked.connect(self._install_verified)
        self.install_button.hide()
        row.addWidget(self.install_button)
        fixed.addLayout(row)
        self.download_path = QLineEdit()
        self.download_path.setReadOnly(True)
        self.download_path.setAccessibleName("Verified OpenCode Desktop package")
        self.download_path.hide()
        fixed.addWidget(self.download_path)

        self.state_view = widgets.StateView()
        fixed.addWidget(self.state_view, 1)
        self.scroll_area = scroll_area()
        self.scroll_area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scroll_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.scroll_area.hide()
        # The column count follows the scroll area's own size, which changes
        # when it is first shown as well as when the window resizes.
        self.scroll_area.installEventFilter(self)
        self.scroll_area.viewport().installEventFilter(self)
        layout.addWidget(self.scroll_area, 1)
        self.groups: list[tuple[str, QLabel]] = []

        context.deps_changed.connect(self._changed)
        context.deps_failed.connect(self._failed)
        theme.signals.changed.connect(self._draw_icons)
        self._draw_icons()

    def _draw_icons(self, *_args: object) -> None:
        widgets.set_icon(
            self.check_button, icons.icon("refresh-cw", theme.color("text-primary"), 16)
        )

    # Reading

    def shown(self) -> None:
        """Show the last report; read nothing new.

        Before any report exists the cached reads are shown, which runs no
        command and reads no network.
        """
        report = self.context.deps()
        if report is None:
            self._show_state()
            self.state_view.show_loading("Reading dependencies")
            self.context.refresh_deps(check_now=False)
            return
        if self._dirty:
            self.draw(report)

    def check_now(self) -> None:
        """Check versions, refreshing OpenCode after a stale Desktop offer."""
        if self.context.deps() is None:
            self._show_state()
            self.state_view.show_loading("Reading dependencies")
        self._set_checking(True)
        force_opencode, self._stale_offer = self._stale_offer, False
        self.context.refresh_deps(check_now=True, force_opencode=force_opencode)

    def _set_checking(self, checking: bool) -> None:
        """Show the header spinner while checking and a report is shown.

        Without a report the state view's spinner shows the read instead.
        """
        self._checking = checking
        shown = checking and self.context.deps() is not None
        self.spinner.setVisible(shown)
        self.checking_label.setVisible(shown)

    def _read_ended(self) -> None:
        # A read that ended may be an earlier one; the check goes on while
        # the context still has a read in flight or waiting.
        self._set_checking(self._checking and self.context.deps_refreshing())

    def _changed(self, report: object) -> None:
        self._read_ended()
        self._clear_alert()
        if not isinstance(report, deps.DepsReport):
            return
        if self.isVisible():
            self.draw(report)
        else:
            self._check_download_offer(report)
            self._dirty = True

    def _failed(self, text: str) -> None:
        self._read_ended()
        if self.context.deps() is None:
            self._show_state()
            self.subtitle.setText("")
            self.state_view.show_error(text, self.check_now)
            return
        self._clear_alert()
        self.alert = widgets.Alert(
            "danger", text, actions=[("Try again", self.check_now)]
        )
        self.alert_area.addWidget(self.alert)
        QWidget.setTabOrder(self.check_button, self.alert.buttons[0])

    def _clear_alert(self) -> None:
        discard(self.alert, self.alert_area)
        self.alert = None

    # OpenCode Desktop

    def stop_download(self) -> None:
        """Cancel pending work before shutdown delivers queued task results."""
        self._stopping = True
        if self._install is not None:
            self._install.stop()
        if self._cancel is not None:
            self._cancel.set()

    def _check_download_offer(self, report: deps.DepsReport) -> None:
        item = self._download_item
        if item is None:
            return
        # A later report can restore the offer before the task finishes.
        self._offer_matches = any(
            row.id in ("opencode", "opencode-desktop")
            and row.status == deps.UPDATE_AVAILABLE
            and row.download_available
            and row.installed == item.installed
            and row.newest == item.newest
            for row in report.components
        )
        if self._offer_matches or self._cancel is not None:
            return
        self._clear_verified_offer()
        if self._install is not None:
            self._install.invalidate()
            return
        self.download_status.clear()
        self.download_status.hide()

    def _clear_verified_offer(self) -> None:
        self._download_item = None
        self._verified = None
        self.install_button.hide()
        self.download_path.clear()
        self.download_path.hide()

    def _download(self, item: deps.Component) -> None:
        tile = self.tiles.get(item.id)
        if (
            self._stopping
            or self._cancel is not None
            or self._install is not None
            or tile is None
            or tile.item is not item
            or self._dirty
        ):
            return
        self._clear_verified_offer()
        cancel = self._cancel = Event()
        self._download_item = item
        self._offer_matches = True
        self.download_status.setText("Checking OpenCode Desktop and GitHub releases…")
        self.download_status.show()
        self.cancel_download.setEnabled(True)
        self.cancel_download.show()
        self._enable_downloads(False)
        env = self.context.env

        def still_displayed(*, published: bool = False) -> bool:
            if self._cancel is not cancel:
                return False
            if self._stopping:
                self._cancel = None
                return False
            if cancel.is_set() and not published:
                self._finish_download("Download cancelled.")
                return False
            if self._offer_matches:
                return True
            self._download_item = None
            self._stale_offer = True
            self._finish_download("OpenCode Desktop changed. Check now and try again.")
            return False

        def prepared(offer: opencode_download.Offer) -> None:
            if not still_displayed():
                return
            dialog = DownloadDialog(offer, self)
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
            dialog.deleteLater()
            if not accepted:
                self._finish_download("Download cancelled.")
                return
            if not still_displayed():
                return
            self.download_status.setText(
                f"Downloading and verifying OpenCode Desktop {offer.version}…"
            )
            self.context.tasks.run(
                partial(opencode_download.download, item, offer, env, cancel),
                downloaded,
                failed,
            )

        def downloaded(package: opencode_download.Verified) -> None:
            if not still_displayed(published=True):
                return
            self._finish_download(
                f"OpenCode Desktop {item.newest} downloaded and verified. "
                "SHA-256 matches GitHub metadata. "
                "Install here or use the saved .deb manually."
            )
            self._verified = package
            self.install_button.show()
            self.download_path.setText(str(package.path))
            self.download_path.setCursorPosition(0)
            self.download_path.show()

        def failed(error: Exception) -> None:
            if self._cancel is not cancel:
                return
            if self._stopping:
                self._cancel = None
                return
            if isinstance(error, opencode_download.StaleOffer):
                self._stale_offer = True
            self._finish_download(
                "Download cancelled."
                if cancel.is_set()
                else f"OpenCode Desktop download failed. {error}"
            )

        self.context.tasks.run(
            partial(opencode_download.prepare, item, env, cancel), prepared, failed
        )

    def _install_verified(self) -> None:
        saved, item = self._verified, self._download_item
        if (
            self._stopping
            or self._install is not None
            or self._cancel is not None
            or saved is None
            or item is None
            or not self._offer_matches
        ):
            return
        updates = self.context.updater
        if updates is not None and not updates.reserve_desktop():
            self.download_status.setText("Wait for the Ember update to finish.")
            return

        def progress(message: str) -> None:
            if not self._stopping and self._install is request:
                self.download_status.setText(message)

        def finished(message: str, refresh: bool) -> None:
            if self._stopping or self._install is not request:
                return
            self._install = None
            self._clear_verified_offer()
            self.download_status.setText(message)
            self._enable_downloads(True)
            if updates is not None:
                updates.release_desktop()
            if refresh:
                self.check_now()
            else:
                self._stale_offer = True

        request = self._install = DesktopInstall(
            self.context, self._transport, saved, progress, finished
        )
        self.install_button.hide()
        self._enable_downloads(False)
        dialog = InstallDialog(saved.offer, self)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        dialog.deleteLater()
        if self._stopping:
            return
        if self._verified is not saved:
            finished(str(opencode_download.StaleOffer()), False)
        elif not accepted:
            self._install = None
            self._enable_downloads(True)
            self.install_button.show()
            self.download_status.setText(
                "Installation cancelled. You can install manually."
            )
            if updates is not None:
                updates.release_desktop()
        else:
            request.start(item)

    def _cancel_download(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
            self.cancel_download.setEnabled(False)
            self.download_status.setText("Cancelling OpenCode Desktop download…")

    def _enable_downloads(self, enabled: bool) -> None:
        for tile in self.tiles.values():
            if tile.download is not None:
                tile.download.setEnabled(enabled)

    def _finish_download(self, message: str) -> None:
        self._cancel = None
        self.cancel_download.hide()
        self.download_status.setText(message)
        self._enable_downloads(True)

    # Drawing

    def _show_state(self) -> None:
        """Hide the tiles and give the state view the content area."""
        self.scroll_area.hide()
        self.state_view.show()

    def draw(self, report: deps.DepsReport) -> None:
        """Draw a report: the subtitle and one tile per component.

        Args:
            report: The dependency report.
        """
        self._dirty = False
        self._check_download_offer(report)
        self.subtitle.setText(subtitle(report))
        self.tiles = {}
        self.groups = []
        self.grids = []
        groups = ordered(report)
        if not groups:
            self._show_state()
            self.state_view.show_empty(
                "package", "No components", "Ember lists no components to check."
            )
            return
        self.state_view.clear()
        self.state_view.hide()
        discard(self.scroll_area.takeWidget())
        column = scroll_column(self.scroll_area)
        column.setContentsMargins(SCREEN_MARGIN, 0, SCREEN_MARGIN, SCREEN_MARGIN)
        column.setSpacing(16)
        for key, title, items in groups:
            heading = QLabel(title)
            heading.setFont(theme.font("heading"))
            column.addWidget(heading)
            self.groups.append((key, heading))
            grid = QGridLayout()
            grid.setHorizontalSpacing(GAP)
            grid.setVerticalSpacing(GAP)
            tiles = []
            for item in items:
                tile = DependencyTile(item, self.context)
                if tile.download is not None:
                    tile.download.setEnabled(
                        self._cancel is None and self._install is None
                    )
                    tile.download.clicked.connect(partial(self._download, item))
                self.tiles[item.id] = tile
                tiles.append(tile)
            self.grids.append((grid, tiles))
            column.addLayout(grid)
        column.addStretch(1)
        self.columns = self.fitting_columns()
        self._place()
        self.scroll_area.show()

    def fitting_columns(self) -> int:
        """Return the most columns, up to three, whose tiles fit beside the scroll bar.

        Each tile is at least as wide as its longest unbroken text, such as a
        long package version. Three such tiles can be wider than the screen;
        the tiles then take two columns, or one.
        """
        if not self.tiles:
            return COLUMNS
        tile = max(t.minimumSizeHint().width() for t in self.tiles.values())
        return fitting_columns(
            tile, self.scroll_area, COLUMNS, GAP, margins=2 * SCREEN_MARGIN
        )

    def _place(self) -> None:
        for grid, tiles in self.grids:
            for tile in tiles:
                grid.removeWidget(tile)
            for index in range(COLUMNS):
                grid.setColumnStretch(index, 1 if index < self.columns else 0)
            for index, tile in enumerate(tiles):
                grid.addWidget(tile, index // self.columns, index % self.columns)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: D102, N802
        if (
            watched is self.scroll_area.viewport()
            and event.type() == QEvent.Type.Resize
        ):
            self.fixed_box.setContentsMargins(
                0, 0, self.width() - self.scroll_area.viewport().width(), 0
            )
        if watched is self.scroll_area and event.type() == QEvent.Type.Resize:
            columns = self.fitting_columns()
            if columns != self.columns:
                self.columns = columns
                self._place()
        return super().eventFilter(watched, event)

    def order(self) -> list[tuple[str, list[str]]]:
        """Return the shown group keys with their component ids, in order."""
        return [
            (
                key,
                [
                    item_id
                    for item_id, tile in self.tiles.items()
                    if tile.item.group == key
                ],
            )
            for key, _heading in self.groups
        ]
