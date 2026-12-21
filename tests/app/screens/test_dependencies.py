import datetime
import hashlib
import threading
import time
from collections.abc import Collection
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget
from pytestqt.qtbot import QtBot

from ember import deps, opencode_download, paths
from ember.app import theme, updater
from ember.app.context import AppContext
from ember.app.screens import dependencies as screen_module
from ember.app.screens.common import SCREEN_MARGIN
from ember.app.screens.dependencies import DependenciesScreen, subtitle
from ember.app.window import MainWindow

from ..test_updater import FakePackageKit  # pyrefly: ignore[missing-import]


def _component(
    id_: str,
    status: str,
    *,
    group: str = "system",
    label: str | None = None,
    installed: str | None = "1.0",
    newest: str | None = "1.0",
    error: str | None = None,
    command: str | None = None,
    command_kind: str | None = None,
    note: str | None = None,
) -> deps.Component:
    return deps.Component(
        id=id_,
        label=label or id_,
        group=group,
        status=status,
        installed=installed,
        newest=newest,
        error=error,
        command=command,
        command_kind=command_kind,
        note=note,
    )


def _report(*items: deps.Component, newest_at: float | None = None) -> deps.DepsReport:
    stamp = time.time() if newest_at is None else newest_at
    return deps.DepsReport(
        components=items,
        installed_read_at={item.id: stamp for item in items},
        newest_read_at={item.id: stamp for item in items},
    )


SAMPLE = (
    _component("tmux", deps.CURRENT, label="tmux"),
    _component(
        "git",
        deps.UPDATE_AVAILABLE,
        label="git",
        newest="2.0",
        command="sudo apt install --only-upgrade git",
        command_kind="update",
    ),
    _component(
        "bubblewrap",
        deps.MISSING,
        label="bubblewrap",
        installed=None,
        command="sudo apt install bubblewrap",
        command_kind="install",
    ),
    _component(
        "python3",
        deps.CHECK_FAILED,
        label="Python",
        newest=None,
        error="newest version: no candidate",
    ),
    _component("bash", deps.CURRENT, label="Bash"),
    _component(
        "claude-desktop",
        deps.MISSING,
        group="apps",
        label="Claude Desktop",
        installed=None,
        newest=None,
        note="Not installed.",
    ),
    _component("codex", deps.CURRENT, group="apps", label="Codex"),
    _component(
        "ember",
        deps.UPDATE_AVAILABLE,
        group="apps",
        label="Ember",
        installed="0.32.0",
        newest="0.33.0-1",
        note="Update Ember in the app or with apt.",
    ),
    _component(
        "pyside6",
        deps.NEWER_UPSTREAM,
        group="libraries",
        label="PySide6",
        installed="6.12.0",
        newest="6.12.1",
        note="Bundled with Ember. Upgrades come through Ember releases.",
    ),
)


class _Calls:
    def __init__(self) -> None:
        self.refresh: list[bool] = []
        self.commands: list[str] = []


def _screen(
    env: dict[str, str],
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    report: deps.DepsReport | None,
) -> tuple[DependenciesScreen, AppContext, _Calls]:
    context = AppContext(env)
    calls = _Calls()
    monkeypatch.setattr(
        context, "refresh_deps", lambda check_now, **_: calls.refresh.append(check_now)
    )

    def run_command(_parent: QWidget, command: str) -> bool:
        calls.commands.append(command)
        return True

    monkeypatch.setattr(context, "run_command", run_command)
    context._deps = report
    widget = DependenciesScreen(context)
    qtbot.addWidget(widget)
    widget.show()
    widget.shown()
    return widget, context, calls


def test_groups_and_order(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    widget, _context, _calls = _screen(env, qtbot, monkeypatch, _report(*SAMPLE))
    assert widget.order() == [
        ("apps", ["ember", "claude-desktop", "codex"]),
        ("system", ["git", "bubblewrap", "python3", "bash", "tmux"]),
        ("libraries", ["pyside6"]),
    ]
    assert [heading.text() for _key, heading in widget.groups] == [
        "Engines and apps",
        "System tools",
        "Ember's libraries",
    ]


def test_empty_group_left_out(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    report = _report(_component("tmux", deps.CURRENT))
    widget, _context, _calls = _screen(env, qtbot, monkeypatch, report)
    assert widget.order() == [("system", ["tmux"])]


def test_tiles_for_every_status(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    widget, _context, _calls = _screen(env, qtbot, monkeypatch, _report(*SAMPLE))
    tiles = widget.tiles
    assert (tiles["git"].badge.text(), tiles["git"].badge.tone()) == ("Update", "info")
    assert tiles["git"].versions.text() == "Installed 1.0 · Newest 2.0"
    assert (tiles["bubblewrap"].badge.text(), tiles["bubblewrap"].badge.tone()) == (
        "Missing",
        "warning",
    )
    assert tiles["bubblewrap"].versions.text() == "Newest 1.0"
    assert (tiles["python3"].badge.text(), tiles["python3"].badge.tone()) == (
        "Check failed",
        "danger",
    )
    assert tiles["python3"].versions.text() == "Installed 1.0 · Newest Not read"
    assert tiles["python3"].error.text() == "newest version: no candidate"
    assert not tiles["python3"].error.isHidden()
    assert (tiles["tmux"].badge.text(), tiles["tmux"].badge.tone()) == (
        "Current",
        "success",
    )
    assert tiles["tmux"].error.isHidden()
    desktop = tiles["claude-desktop"]
    assert desktop.versions.isHidden()
    assert desktop.note is not None
    assert desktop.note.text() == "Not installed."
    ember = tiles["ember"]
    assert ember.label.text() == "Ember"
    assert ember.versions.text() == "Installed 0.32.0 · Newest 0.33.0-1"
    assert ember.note is not None
    assert ember.note.text() == "Update Ember in the app or with apt."
    pyside = tiles["pyside6"]
    assert (pyside.badge.text(), pyside.badge.tone()) == ("Newer upstream", "neutral")
    assert pyside.versions.text() == "Installed 6.12.0 · Upstream 6.12.1"
    assert pyside.note is not None
    assert pyside.note.text() == (
        "Bundled with Ember. Upgrades come through Ember releases."
    )


def test_command_only_for_update_and_install(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    widget, _context, _calls = _screen(env, qtbot, monkeypatch, _report(*SAMPLE))
    with_command = {
        key: tile.command.command()
        for key, tile in widget.tiles.items()
        if tile.command is not None
    }
    assert with_command == {
        "git": "sudo apt install --only-upgrade git",
        "bubblewrap": "sudo apt install bubblewrap",
    }
    assert widget.tiles["tmux"].note is None


def test_run_goes_through_the_context(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    widget, _context, calls = _screen(env, qtbot, monkeypatch, _report(*SAMPLE))
    command = widget.tiles["git"].command
    assert command is not None
    command.run_button.click()
    assert calls.commands == ["sudo apt install --only-upgrade git"]


def test_opening_reads_nothing_new(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    widget, _context, calls = _screen(env, qtbot, monkeypatch, _report(*SAMPLE))
    widget.shown()
    assert calls.refresh == []


def test_check_now_reads(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    widget, context, calls = _screen(env, qtbot, monkeypatch, _report(*SAMPLE))
    widget.check_button.click()
    assert calls.refresh == [True]
    assert widget.check_button.isEnabled()
    assert not widget.checking_label.isHidden()
    report = _report(_component("tmux", deps.CURRENT))
    context._deps = report
    context.deps_changed.emit(report)
    assert widget.checking_label.isHidden()
    assert widget.order() == [("system", ["tmux"])]


def test_no_report_shows_loading_then_report(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    widget, context, calls = _screen(env, qtbot, monkeypatch, None)
    assert calls.refresh == [False]
    assert widget.scroll_area.isHidden()
    qtbot.waitUntil(lambda: widget.state_view.loading.isVisible(), timeout=2000)
    report = _report(*SAMPLE)
    context._deps = report
    context.deps_changed.emit(report)
    assert not widget.state_view.loading.isVisible()
    assert widget.state_view.isHidden()
    assert not widget.scroll_area.isHidden()
    assert "claude-desktop" in widget.tiles


def test_error_without_report_offers_try_again(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    widget, context, calls = _screen(env, qtbot, monkeypatch, None)
    context.deps_failed.emit("Ember could not read its dependencies: broken.")
    assert widget.state_view.error.isVisible()
    assert widget.state_view.error_text.text().startswith("Ember could not read")
    widget.state_view.retry_button.click()
    assert calls.refresh == [False, True]


def test_error_with_report_keeps_tiles(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    widget, context, calls = _screen(env, qtbot, monkeypatch, _report(*SAMPLE))
    context.deps_failed.emit("Ember could not read its dependencies: broken.")
    assert widget.alert is not None
    assert widget.alert.tone() == "danger"
    assert not widget.scroll_area.isHidden()
    widget.alert.buttons[0].click()
    assert calls.refresh == [True]
    context.deps_changed.emit(context.deps())
    assert widget.alert is None


def test_redraw_waits_while_hidden(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    widget, context, _calls = _screen(env, qtbot, monkeypatch, _report(*SAMPLE))
    widget.hide()
    report = _report(_component("tmux", deps.CURRENT))
    context._deps = report
    context.deps_changed.emit(report)
    assert "git" in widget.tiles
    widget.show()
    widget.shown()
    assert list(widget.tiles) == ["tmux"]


def test_empty_report(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    widget, _context, _calls = _screen(env, qtbot, monkeypatch, _report())
    assert widget.state_view.empty.isVisible()
    assert not widget.state_view.isHidden()
    assert widget.scroll_area.isHidden()


def test_tiles_take_the_whole_content_area(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    widget, _context, _calls = _screen(env, qtbot, monkeypatch, _report(*SAMPLE))
    widget.resize(1000, 800)
    qtbot.waitUntil(lambda: widget.scroll_area.height() > 0, timeout=2000)
    assert widget.state_view.isHidden()
    assert widget.scroll_area.geometry().top() < 200


@pytest.mark.parametrize("width", [1100, 900, 700, 500])
def test_tiles_never_run_under_the_scroll_bar(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, width: int
) -> None:
    widget, _context, _calls = _screen(env, qtbot, monkeypatch, _report(*SAMPLE))
    widget.resize(width, 300)
    area = widget.scroll_area
    qtbot.waitUntil(lambda: area.widget() is not None, timeout=2000)
    qtbot.wait(100)
    content = area.widget()
    assert content is not None
    assert area.verticalScrollBar().isVisible()
    assert content.width() <= area.viewport().width()
    for tile in widget.tiles.values():
        right = tile.mapTo(content, tile.rect().topRight()).x()
        assert right < area.viewport().width()


@pytest.mark.parametrize("width", [1100, 900, 700, 500])
def test_tiles_keep_a_margin_beside_the_scroll_bar(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, width: int
) -> None:
    report = _report(
        *(_component(f"tool-{index}", deps.CURRENT) for index in range(30))
    )
    widget, _context, _calls = _screen(env, qtbot, monkeypatch, report)
    widget.resize(width, 300)
    area = widget.scroll_area
    bar = area.verticalScrollBar()
    qtbot.waitUntil(bar.isVisible, timeout=2000)
    qtbot.wait(100)
    assert area.geometry().right() == widget.rect().right()
    bar_left = bar.mapTo(area, bar.rect().topLeft()).x()
    for tile in widget.tiles.values():
        tile_right = tile.mapTo(area, tile.rect().topRight()).x()
        assert bar_left - tile_right - 1 >= SCREEN_MARGIN


def test_first_report_in_a_wide_window_uses_three_columns(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    widget, _context, _calls = _screen(env, qtbot, monkeypatch, None)
    widget.resize(1400, 600)
    qtbot.wait(100)
    widget.context.deps_changed.emit(
        _report(
            *(
                _component(str(i), deps.CURRENT, label="System component")
                for i in range(6)
            )
        )
    )
    qtbot.waitUntil(lambda: bool(widget.tiles), timeout=2000)
    qtbot.waitUntil(lambda: widget.columns == 3, timeout=2000)


def test_columns_drop_when_three_do_not_fit(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    widget, _context, _calls = _screen(
        env,
        qtbot,
        monkeypatch,
        _report(
            *(
                _component(str(i), deps.CURRENT, label="System component")
                for i in range(6)
            )
        ),
    )
    widget.resize(1400, 600)
    qtbot.waitUntil(lambda: widget.columns == 3, timeout=2000)
    widget.resize(500, 600)
    qtbot.waitUntil(lambda: widget.columns == 1, timeout=2000)
    widget.resize(1400, 600)
    qtbot.waitUntil(lambda: widget.columns == 3, timeout=2000)


def test_subtitle_counts() -> None:
    now = time.time()
    current = _component("a", deps.CURRENT)
    update = _component("b", deps.UPDATE_AVAILABLE)
    missing = _component("c", deps.MISSING)
    failed = _component("d", deps.CHECK_FAILED)
    upstream = _component("e", deps.NEWER_UPSTREAM, group="libraries")
    clock = datetime.datetime.fromtimestamp(now).strftime("%H:%M")
    assert subtitle(_report(current, newest_at=now), now) == (
        f"Everything is current. Newest versions read today {clock}."
    )
    assert subtitle(_report(current, upstream, newest_at=now), now) == (
        f"No updates to apply. Newest versions read today {clock}."
    )
    assert subtitle(_report(update, update, update, newest_at=now), now) == (
        f"3 updates available. Newest versions read today {clock}."
    )
    assert subtitle(_report(missing, newest_at=now), now).startswith("1 item missing. ")
    assert subtitle(_report(update, missing, failed, failed, newest_at=now), now) == (
        "1 update available, 1 item missing and 2 checks failed. "
        f"Newest versions read today {clock}."
    )
    assert subtitle(_report(failed, newest_at=now), now).startswith("1 check failed.")


def test_subtitle_newest_coverage() -> None:
    now = time.time()
    clock = datetime.datetime.fromtimestamp(now - 3600).strftime("%H:%M")
    items = (_component("a", deps.CURRENT), _component("b", deps.CHECK_FAILED))
    none_read = deps.DepsReport(
        components=items,
        installed_read_at={"a": now, "b": now},
        newest_read_at={"a": None, "b": None},
    )
    assert subtitle(none_read, now).endswith("Newest versions not read yet.")
    partial = deps.DepsReport(
        components=items,
        installed_read_at={"a": now, "b": now},
        newest_read_at={"a": now - 3600, "b": None},
    )
    expected = f"Some newest versions not read; the others read today {clock}."
    if datetime.datetime.fromtimestamp(now - 3600).date() != (
        datetime.datetime.fromtimestamp(now).date()
    ):
        expected = f"Some newest versions not read; the others read yesterday {clock}."
    assert subtitle(partial, now).endswith(expected)


def test_keyboard_reach(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    widget, _context, _calls = _screen(env, qtbot, monkeypatch, _report(*SAMPLE))
    widget.check_button.setFocus()
    expected = [widget.check_button]
    for key in ("git", "bubblewrap"):
        command = widget.tiles[key].command
        assert command is not None
        expected += [command.copy_button, command.run_button]
    reached = []
    for _step in range(len(expected)):
        reached.append(widget.focusWidget())
        widget.focusNextChild()
    assert reached == expected


def test_sidebar_count_follows_deps_changed(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    context = AppContext(env)
    monkeypatch.setattr(context, "refresh_deps", lambda check_now: None)
    window = MainWindow(context, has_tray=True, quit_app=lambda: None)
    qtbot.addWidget(window)
    with qtbot.waitSignal(context.settings_changed, timeout=5000):
        context.reload_settings()
    window.show()
    window.show_screen("dependencies")
    widget = window.screen_widget("dependencies")
    assert isinstance(widget, DependenciesScreen)
    report = _report(*SAMPLE)
    context._deps = report
    context.deps_changed.emit(report)
    assert window.nav["dependencies"].count() == report.counts() == 4
    assert widget.subtitle.text().startswith(
        "2 updates available, 2 items missing and 1 check failed."
    )
    assert screen_module.ordered(report)[0][0] == "apps"
    failed_skill = replace(
        _component("ember-skill", deps.CHECK_FAILED, group="apps"),
        installed_kind="skill",
        newest_kind="none",
        link_state="broken link",
    )
    report = _report(*SAMPLE, failed_skill)
    context._deps = report
    context.deps_changed.emit(report)
    assert window.nav["dependencies"].count() == report.counts() == 5


def test_check_now_without_a_report_shows_one_spinner(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    widget, _context, calls = _screen(env, qtbot, monkeypatch, None)
    widget.check_button.click()
    assert calls.refresh == [False, True]
    assert widget.spinner.isHidden()
    assert widget.checking_label.isHidden()
    qtbot.waitUntil(lambda: widget.state_view.loading.isVisible(), timeout=2000)


def test_an_earlier_read_keeps_the_check_spinner(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    gates = {False: threading.Event(), True: threading.Event()}
    asked: list[bool] = []

    def read(
        _env: object,
        *,
        installed: bool,
        newest: str,
        exclude: Collection[str],
        force_newest: Collection[str],
        fetch: deps.Fetch,
    ) -> deps.DepsReport:
        asked.append(installed)
        gates[installed].wait(5)
        if installed:
            return _report(_component("tmux", deps.CURRENT))
        return _report(*SAMPLE)

    monkeypatch.setattr(deps, "read", read)
    context = AppContext(env)
    with qtbot.waitSignal(context.settings_changed, timeout=5000):
        context.reload_settings()
    widget = DependenciesScreen(context)
    qtbot.addWidget(widget)
    widget.show()
    widget.shown()
    widget.check_button.click()
    assert widget.spinner.isHidden()
    with qtbot.waitSignal(context.deps_changed, timeout=5000):
        gates[False].set()
    assert "claude-desktop" in widget.tiles
    assert not widget.spinner.isHidden()
    assert not widget.checking_label.isHidden()
    with qtbot.waitSignal(context.deps_changed, timeout=5000):
        gates[True].set()
    assert asked == [False, True]
    assert widget.spinner.isHidden()
    assert widget.checking_label.isHidden()
    assert widget.order() == [("system", ["tmux"])]


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_unidentified_install_shows_path_command_and_note(
    env: dict[str, str],
    qtbot: QtBot,
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    theme.apply(qapp, mode)
    item = replace(
        _component(
            "codex",
            deps.UPDATE_AVAILABLE,
            group="apps",
            newest="2.0",
            command="/tools/bin/codex update",
            command_kind="update",
            note="Ember could not tell how the tool was installed.",
        ),
        resolved_path="/tools/unknown/codex",
    )
    widget, _context, calls = _screen(env, qtbot, monkeypatch, _report(item))
    tile = widget.tiles["codex"]
    assert tile.badge.text() == "Update"
    assert tile.resolved_path.text() == item.resolved_path
    assert not tile.resolved_path.isHidden()
    assert (
        tile.resolved_path.textInteractionFlags()
        & Qt.TextInteractionFlag.TextSelectableByMouse
    )
    assert tile.note is not None and tile.note.text() == item.note
    assert not tile.note.isHidden()
    assert tile.command is not None and tile.command.command() == item.command
    tile.command.run_button.click()
    assert calls.commands == [item.command]


@pytest.mark.parametrize("mode", ["light", "dark"])
@pytest.mark.parametrize(
    ("state", "status", "command", "note"),
    [
        ("installed", deps.CURRENT, None, None),
        ("missing", deps.MISSING, "emb skill install", None),
        ("broken link", deps.CHECK_FAILED, "emb skill install", None),
        ("other link", deps.CHECK_FAILED, "emb skill install --force", None),
        ("folder", deps.CHECK_FAILED, None, "Move /skill, then run emb skill install."),
        ("file", deps.CHECK_FAILED, None, "Move /skill, then run emb skill install."),
        ("missing", deps.MISSING, None, "Reinstall Ember."),
    ],
)
def test_skill_tile(
    env: dict[str, str],
    qtbot: QtBot,
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    state: str,
    status: str,
    command: str | None,
    note: str | None,
) -> None:
    theme.apply(qapp, mode)
    item = replace(
        _component(
            "ember-skill",
            status,
            group="apps",
            label="ember skill",
            installed=None,
            newest=None,
            error=state if status == deps.CHECK_FAILED else None,
            command=command,
            command_kind="install" if command else None,
            note=note,
        ),
        installed_kind="skill",
        newest_kind="none",
        link_state=state,
    )
    report = _report(item)
    assert "Newest versions" not in subtitle(report)
    widget, _context, calls = _screen(env, qtbot, monkeypatch, report)
    assert widget.order() == [("apps", ["ember-skill"])]
    tile = widget.tiles[item.id]
    assert tile.versions.text() == state
    assert tile.versions.isVisible()
    assert tile.error.isHidden()
    assert tile.badge.text() == screen_module.BADGES[status][0]
    if command:
        assert tile.command is not None
        assert tile.command.command() == command
        tile.command.run_button.click()
        assert calls.commands == [command]
    else:
        assert tile.command is None
    if note:
        assert tile.note is not None and tile.note.text() == note
    else:
        assert tile.note is None


def test_skill_does_not_make_newest_summary_incomplete() -> None:
    now = time.time()
    item = replace(
        _component("ember-skill", deps.CHECK_FAILED),
        installed_kind="skill",
        newest_kind="none",
        link_state="broken link",
    )
    report = deps.DepsReport(
        components=(_component("tool", deps.CURRENT), item),
        installed_read_at={"tool": now, "ember-skill": now},
        newest_read_at={"tool": now, "ember-skill": None},
    )
    assert "Newest versions read today" in subtitle(report, now)
    assert "not read" not in subtitle(report, now)
    assert report.counts() == 1


def test_opencode_desktop_tile(
    env: dict[str, str],
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The active CLI path and manual download note have no Run button."""
    item = replace(
        _component(
            "opencode",
            deps.UPDATE_AVAILABLE,
            group="apps",
            label="OpenCode Desktop + CLI (active CLI)",
            note="Download the .deb from https://opencode.ai/download.",
        ),
        active_cli=True,
        resolved_path="/usr/share/opencode/opencode-cli",
    )
    widget, _context, _calls = _screen(env, qtbot, monkeypatch, _report(item))
    tile = widget.tiles["opencode"]
    assert tile.resolved_path.isVisible()
    assert tile.note is not None and tile.note.text() == item.note
    assert tile.command is None


@pytest.mark.parametrize(
    ("command", "kind", "path", "shown"),
    [
        ("codex update", "update", "/tools/codex", True),
        (None, "update", "/tools/codex", False),
        ("install codex", "install", "/tools/codex", False),
        ("codex update", None, "/tools/codex", False),
        ("codex update", "update", None, False),
        (None, None, "/tools/codex", False),
    ],
)
def test_resolved_path_shown_only_with_update_command(
    env: dict[str, str],
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    command: str | None,
    kind: str | None,
    path: str | None,
    shown: bool,
) -> None:
    item = replace(
        _component("codex", deps.CURRENT, command=command, command_kind=kind),
        resolved_path=path,
    )
    widget, _context, _calls = _screen(env, qtbot, monkeypatch, _report(item))
    assert widget.tiles["codex"].resolved_path.isVisible() is shown


@pytest.mark.parametrize("width", [576, 1400])
def test_screen_fits_width(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, width: int
) -> None:
    from .test_common import assert_screen_fits  # pyrefly: ignore[missing-import]

    app = QApplication.instance()
    assert isinstance(app, QApplication)
    theme.apply(app, "light")
    screen, _context, _calls = _screen(env, qtbot, monkeypatch, _report(*SAMPLE))
    screen.resize(width, 480)
    qtbot.wait(50)
    assert screen.width() == width
    assert_screen_fits(screen)
    content = screen.scroll_area.widget()
    assert content is not None
    assert screen.fixed.width() == content.width()
    assert screen.fixed.x() == content.x()
    screen._set_checking(True)
    qtbot.wait(20)
    assert screen.width() == width
    for child in screen.fixed.findChildren(QWidget):
        if child.isVisible():
            left = child.mapTo(screen, child.rect().topLeft()).x()
            assert 0 <= left <= left + child.width() <= width


@pytest.mark.parametrize(
    "result",
    [
        "success",
        "late",
        "decline",
        "cancel",
        "failure",
        "stale",
        "superseded",
        "restored",
        "restored_hidden",
    ],
)
def test_desktop_download(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, result: str
) -> None:
    item = replace(
        _component(
            "opencode-desktop",
            deps.UPDATE_AVAILABLE,
            group="apps",
            label="OpenCode Desktop + CLI",
            installed="2.6.3",
            newest="2.6.4",
            note="Download the .deb from https://opencode.ai/download.",
        ),
        download_available=True,
    )
    active = _component("opencode", deps.UPDATE_AVAILABLE, command="opencode upgrade")
    report = _report(active, item)
    offer = opencode_download.Offer("2.6.3", "2.6.4", 161131556, "c" * 64)
    started = threading.Event()
    finish = threading.Event()
    events: list[str] = []
    gui = threading.get_ident()
    path = Path(env["HOME"]) / "verified package.deb"

    def prepare(
        row: deps.Component, environment: dict[str, str], cancel: threading.Event
    ) -> opencode_download.Offer:
        assert threading.get_ident() != gui
        assert row == item and environment == env and not cancel.is_set()
        events.append("prepare")
        return offer

    def confirm(dialog: screen_module.DownloadDialog) -> int:
        assert threading.get_ident() == gui
        text = " ".join(label.text() for label in dialog.findChildren(QLabel))
        assert all(
            value in text
            for value in (offer.url, "2.6.3", "2.6.4", "161,131,556", offer.sha256)
        )
        assert [
            b.text() for b in dialog.findChildren(QPushButton) if b.isDefault()
        ] == ["Cancel"]
        events.append("confirm")
        if result == "stale":
            widget.draw(_report(active, replace(item, newest="2.6.5")))
        return int(result != "decline")

    def download(
        row: deps.Component,
        confirmed: opencode_download.Offer,
        environment: dict[str, str],
        cancel: threading.Event,
    ) -> opencode_download.Verified:
        assert threading.get_ident() != gui
        assert row == item and confirmed == offer and environment == env
        events.append("download")
        started.set()
        assert finish.wait(5)
        if cancel.is_set():
            raise deps.ReadError("cancelled")
        if result == "failure":
            raise deps.ReadError("SHA-256 mismatch")
        path.write_bytes(b"verified")
        return opencode_download.Verified(path, offer, path.stat())

    monkeypatch.setattr(opencode_download, "prepare", prepare)
    monkeypatch.setattr(opencode_download, "download", download)
    monkeypatch.setattr(screen_module.DownloadDialog, "exec", confirm)
    widget, context, calls = _screen(env, qtbot, monkeypatch, report)
    assert not events and widget.tiles[active.id].download is None
    button = widget.tiles[item.id].download
    assert button is not None and widget.tiles[item.id].command is None
    button.click()
    assert not button.isEnabled()
    if result not in ("decline", "stale"):
        try:
            qtbot.waitUntil(started.is_set)
            context.deps_changed.emit(report)
            button = widget.tiles[item.id].download
            assert button is not None and not button.isEnabled()
            button.click()
            assert widget.cancel_download.isVisible()
            if result == "cancel":
                widget.cancel_download.click()
            if result in ("restored", "restored_hidden"):
                if result == "restored_hidden":
                    widget.hide()
                    context._deps = _report()
                else:
                    failed = replace(
                        item,
                        status=deps.CHECK_FAILED,
                        newest=None,
                        download_available=False,
                    )
                    context._deps = _report(active, failed)
                context.deps_changed.emit(context._deps)
                context._deps = report
                context.deps_changed.emit(report)
            if result == "superseded":
                widget.hide()
                context._deps = _report(active, replace(item, newest="2.6.5"))
                context.deps_changed.emit(context._deps)
        finally:
            finish.set()
        if result == "late":
            # The worker returned its published path. Qt has not delivered it yet.
            assert context.tasks.wait(5000)
            assert widget.cancel_download.isEnabled()
            widget.cancel_download.click()
    qtbot.waitUntil(lambda: context.tasks.pending() == 0)
    assert events == ["prepare", "confirm"] + (
        [] if result in ("decline", "stale") else ["download"]
    )
    if result == "restored_hidden":
        assert widget.download_path.text() == str(path)
        widget.show()
        widget.shown()
    button = widget.tiles[item.id].download
    assert button is not None and button.isEnabled()
    assert not widget.cancel_download.isVisible()
    assert not calls.commands and not calls.refresh
    if result == "superseded":
        widget.show()
        widget.shown()
        assert "changed" in widget.download_status.text()
        assert not widget.download_path.text()
        return
    context.deps_changed.emit(report)
    completed = result in ("success", "late", "restored", "restored_hidden")
    assert widget.download_path.isVisible() == completed
    message = widget.download_status.text()
    if completed:
        assert "downloaded and verified" in message
        assert "matches GitHub metadata" in message and "manually" in message
        assert widget.download_path.text() == str(path)
        widget.download_path.selectAll()
        assert widget.download_path.selectedText() == str(path)
    elif result == "failure":
        assert "SHA-256 mismatch" in message
    elif result == "stale":
        assert "changed" in message
    else:
        assert "cancelled" in message


@pytest.mark.parametrize("mixed", [False, True])
def test_stale_offer_forces_only_next_explicit_check(
    env: dict[str, str], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, mixed: bool
) -> None:
    desktop = replace(
        _component(
            "opencode-desktop" if mixed else "opencode",
            deps.UPDATE_AVAILABLE,
            installed="2.6.3",
            newest="2.6.4",
        ),
        download_available=True,
    )
    report = (
        _report(_component("opencode", deps.CURRENT), desktop)
        if mixed
        else _report(desktop)
    )
    context = AppContext(env)
    context._deps = report
    widget = DependenciesScreen(context)
    qtbot.addWidget(widget)
    widget.show()
    widget.shown()
    reads: list[tuple[str, tuple[str, ...]]] = []

    def prepare(*_args: object) -> None:
        raise opencode_download.StaleOffer()

    def read(
        _env: object, *, newest: str, force_newest: tuple[str, ...], **_kwargs: object
    ) -> deps.DepsReport:
        reads.append((newest, force_newest))
        return report

    monkeypatch.setattr(opencode_download, "prepare", prepare)
    monkeypatch.setattr(deps, "read", read)
    button = widget.tiles[desktop.id].download
    assert button is not None
    button.click()
    qtbot.waitUntil(lambda: context.tasks.pending() == 0)
    assert "Check now" in widget.download_status.text()
    assert not reads
    for live in (False, True):
        with qtbot.waitSignal(context.deps_changed):
            context.refresh_deps(check_now=live)
    for _ in range(2):
        with qtbot.waitSignal(context.deps_changed):
            widget.check_button.click()
    assert reads == [("never", ()), ("due", ()), ("due", ("opencode",)), ("due", ())]


@pytest.mark.parametrize("hidden", [False, True])
@pytest.mark.parametrize("change", ["installed", "newer", "different", "empty"])
def test_verified_guidance_follows_report(
    env: dict[str, str],
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    hidden: bool,
    change: str,
) -> None:
    item = replace(
        _component(
            "opencode", deps.UPDATE_AVAILABLE, installed="2.6.3", newest="2.6.4"
        ),
        download_available=True,
    )
    path = tmp_path / "verified.deb"
    path.write_bytes(b"verified")
    offer = opencode_download.Offer("2.6.3", "2.6.4", 8, "c" * 64)
    monkeypatch.setattr(opencode_download, "prepare", lambda *_: offer)
    package = opencode_download.Verified(path, offer, path.stat())
    monkeypatch.setattr(opencode_download, "download", lambda *_: package)
    monkeypatch.setattr(screen_module.DownloadDialog, "exec", lambda _: 1)
    widget, context, _ = _screen(env, qtbot, monkeypatch, _report(item))
    button = widget.tiles[item.id].download
    assert button is not None
    button.click()
    qtbot.waitUntil(widget.download_path.isVisible)
    if hidden:
        widget.hide()
    context._deps = _report(SAMPLE[0], replace(item, id="opencode-desktop"))
    context.deps_changed.emit(context._deps)
    assert widget.download_path.text() == str(path)
    assert "Install" in widget.download_status.text()
    if change == "empty":
        report = _report()
    elif change == "different":
        report = _report(replace(item, newest="2.6.5"))
    else:
        version = "2.6.4" if change == "installed" else "2.7.0"
        report = _report(
            replace(
                item,
                installed=version,
                newest=version,
                status=deps.CURRENT,
                download_available=False,
            )
        )
    context._deps = report
    context.deps_changed.emit(report)
    assert not widget.download_path.text() and not widget.download_status.text()
    widget.show()
    widget.shown()
    assert not widget.download_path.isVisible()
    assert not widget.download_status.isVisible()
    assert path.read_bytes() == b"verified"


@dataclass
class _Desktop:
    widget: DependenciesScreen
    context: AppContext
    calls: _Calls
    transport: FakePackageKit
    updates: updater.Updater
    original: Path
    installed: str = "2.6.3"


_TARGET = "opencode;2.6.4;amd64;local"


@pytest.fixture
def desktop_update(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch, qtbot: QtBot
) -> _Desktop:
    item = replace(
        _component(
            "opencode-desktop", deps.UPDATE_AVAILABLE, installed="2.6.3", newest="2.6.4"
        ),
        download_available=True,
    )
    report = _report(_component("opencode", deps.CURRENT), item)
    transport = FakePackageKit()
    monkeypatch.setattr(updater, "QtPackageKit", lambda _: transport)
    widget, context, calls = _screen(env, qtbot, monkeypatch, report)
    updates = updater.Updater(context, "1.0", lambda: pytest.fail("Restarted Ember"))
    root = paths.cache_dir(env)
    folder = paths.ensure_private_dir(root / "opencode-desktop" / "release", root=root)
    path = folder / "opencode-desktop-linux-amd64.deb"
    data = b"fake package"
    path.write_bytes(data)
    path.chmod(0o600)
    offer = opencode_download.Offer(
        "2.6.3", "2.6.4", len(data), hashlib.sha256(data).hexdigest()
    )
    saved = opencode_download.Verified(path, offer, path.stat())
    harness = _Desktop(widget, context, calls, transport, updates, path)
    gui = threading.get_ident()

    def installed(_: object) -> str:
        assert threading.get_ident() != gui
        if not harness.installed:
            raise deps.ReadError("bundled CLI differs")
        return harness.installed

    def inspect(package: Path, version: str, _: object) -> None:
        assert threading.get_ident() != gui
        assert package != path and package.read_bytes() == data
        assert version == offer.version

    def confirm(dialog: screen_module.InstallDialog) -> int:
        assert threading.get_ident() == gui and updates.holds_restart()
        text = " ".join(label.text() for label in dialog.findChildren(QLabel))
        for value in (
            offer.url,
            offer.sha256,
            offer.installed,
            offer.version,
            "not authenticated by apt",
            "Polkit",
            "Save",
            "quit",
            "Restart",
        ):
            assert value in text
        assert [
            b.text() for b in dialog.findChildren(QPushButton) if b.isDefault()
        ] == ["Cancel"]
        return 1

    monkeypatch.setattr(deps, "desktop_version", installed)
    monkeypatch.setattr(deps, "debian_older", lambda *_: True)
    monkeypatch.setattr(deps, "validate_debian_version", lambda *_: None)
    monkeypatch.setattr(opencode_download, "_github", lambda *_: offer)
    monkeypatch.setattr(opencode_download, "_inspect", inspect)
    monkeypatch.setattr(opencode_download, "download", lambda *_: saved)
    monkeypatch.setattr(screen_module.DownloadDialog, "exec", lambda _: 1)
    monkeypatch.setattr(screen_module.InstallDialog, "exec", confirm)
    assert widget.install_button.isHidden()
    button = widget.tiles[item.id].download
    assert button is not None
    button.click()
    qtbot.waitUntil(widget.install_button.isVisible)
    assert not transport.calls and not updates.holds_restart()
    return harness


@pytest.mark.parametrize(
    ("installed", "error", "result"),
    [
        ("2.6.4", None, "Restart OpenCode Desktop"),
        ("2.6.3", None, "Found 2.6.3"),
        ("", None, "bundled CLI differs"),
        ("2.6.3", "Authorization denied", "Authorization denied"),
        ("2.6.3", "PackageKit cancelled", "PackageKit cancelled"),
    ],
)
def test_desktop_install(
    desktop_update: _Desktop,
    qtbot: QtBot,
    installed: str,
    error: str | None,
    result: str,
) -> None:
    h = desktop_update
    widget, calls = h.widget, h.transport.calls
    widget.install_button.click()
    widget.install_button.click()
    assert h.updates.holds_restart()
    qtbot.waitUntil(lambda: len(calls) == 1)
    simulate = calls[0]
    assert simulate.method == "InstallFiles" and simulate.arguments[0] == 4
    files = simulate.arguments[1]
    assert isinstance(files, list) and len(files) == 1
    snapshot = Path(files[0])
    assert snapshot != h.original and snapshot.read_bytes() == h.original.read_bytes()
    h.context.deps_changed.emit(h.context.deps())
    button = widget.tiles["opencode-desktop"].download
    assert button is not None and not button.isEnabled()
    simulate.finish((23, _TARGET), (11, _TARGET), (18, _TARGET))
    simulate.finish((11, _TARGET))
    qtbot.waitUntil(lambda: len(calls) == 2)
    assert calls[1].method == "InstallFiles" and calls[1].arguments == [0, files]
    assert snapshot.exists() and not h.calls.refresh
    h.installed = installed
    calls[1].finish(error=error)
    calls[1].finish()
    qtbot.waitUntil(lambda: h.context.tasks.pending() == 0)
    assert h.calls.refresh == [True] and not h.calls.commands
    assert not snapshot.exists() and not h.updates.holds_restart()
    assert widget.download_path.isHidden() and not widget.download_path.text()
    h.context.deps_changed.emit(_report())
    assert result in widget.download_status.text()
    assert h.original.exists()
    widget.install_button.click()
    assert len(calls) == 2 and widget.install_button.isHidden()


@pytest.mark.parametrize(
    "change", ["stale", "shutdown", "changed", "empty", "denied", "newer"]
)
def test_desktop_simulation_stops(
    desktop_update: _Desktop, qtbot: QtBot, change: str
) -> None:
    h = desktop_update
    h.widget.install_button.click()
    qtbot.waitUntil(lambda: len(h.transport.calls) == 1)
    simulation = h.transport.calls[0]
    files = simulation.arguments[1]
    assert isinstance(files, list)
    snapshot = Path(files[0])
    if change == "shutdown":
        h.widget.stop_download()
    elif change == "stale":
        h.widget.hide()
        h.context.deps_changed.emit(_report())
        assert h.widget.download_path.isHidden() and not h.widget.download_path.text()
        h.context.deps_changed.emit(h.context.deps())
    elif change == "changed":
        snapshot.write_bytes(b"changed")
    elif change == "newer":
        h.installed = "2.6.5"
    elif change == "empty":
        simulation.finish()
    elif change == "denied":
        simulation.finish(error="denied")
    simulation.finish((12, _TARGET))
    qtbot.waitUntil(lambda: h.context.tasks.pending() == 0)
    assert not snapshot.exists() and h.original.exists()
    assert len(h.transport.calls) == 1
    assert not h.calls.refresh and not h.calls.commands
    if change != "shutdown":
        assert "failed" in h.widget.download_status.text()
        assert h.widget.download_path.isHidden() and not h.widget.download_path.text()
        assert not h.updates.holds_restart()


@pytest.mark.parametrize("change", ["decline", "stale", "unavailable", "busy"])
def test_desktop_confirmation(
    desktop_update: _Desktop, monkeypatch: pytest.MonkeyPatch, qtbot: QtBot, change: str
) -> None:
    h = desktop_update

    def confirm(_: object) -> int:
        if change == "stale":
            h.context.deps_changed.emit(_report())
            assert h.widget.download_path.isHidden()
            assert not h.widget.download_path.text()
        return int(change != "decline")

    def unavailable(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("PackageKit unavailable")

    monkeypatch.setattr(screen_module.InstallDialog, "exec", confirm)
    if change == "unavailable":
        monkeypatch.setattr(h.transport, "transact", unavailable)
    if change == "busy":
        h.updates._busy = True
    h.widget.install_button.click()
    qtbot.waitUntil(lambda: h.context.tasks.pending() == 0)
    reason = {
        "decline": "cancelled",
        "stale": "changed",
        "unavailable": "unavailable",
        "busy": "Wait",
    }
    assert reason[change] in h.widget.download_status.text()
    assert not h.transport.calls and h.original.exists()
    assert h.updates.holds_restart() == (change == "busy")
    if change in ("decline", "busy"):
        assert h.widget.download_path.isVisible()
        assert h.widget.download_path.text() == str(h.original)
        assert h.widget.install_button.isVisible()
    else:
        assert h.widget.download_path.isHidden() and not h.widget.download_path.text()
        assert h.widget.install_button.isHidden()


@pytest.mark.parametrize("replace_file", [False, True])
def test_invalid_download_retires_manual_path(
    desktop_update: _Desktop, qtbot: QtBot, replace_file: bool
) -> None:
    h = desktop_update
    if replace_file:
        replacement = h.original.with_suffix(".new")
        replacement.write_bytes(h.original.read_bytes())
        replacement.chmod(0o600)
        replacement.replace(h.original)
    else:
        h.original.write_bytes(b"edited")
    content = h.original.read_bytes()
    h.widget.install_button.click()
    qtbot.waitUntil(lambda: h.context.tasks.pending() == 0)
    assert not h.transport.calls
    assert h.widget.download_path.isHidden() and not h.widget.download_path.text()
    assert h.widget.install_button.isHidden()
    h.context.deps_changed.emit(_report())
    assert "failed" in h.widget.download_status.text()
    assert h.original.read_bytes() == content


@pytest.mark.parametrize("stop", [False, True])
def test_desktop_queued_recheck_cannot_dispatch(
    desktop_update: _Desktop, qtbot: QtBot, stop: bool
) -> None:
    h = desktop_update
    h.widget.install_button.click()
    qtbot.waitUntil(lambda: len(h.transport.calls) == 1)
    h.transport.calls[0].finish((11, _TARGET))
    # The worker completed, but its GUI callback is still queued.
    assert h.context.tasks.wait(5000)
    if stop:
        h.widget.stop_download()
    else:
        h.context.deps_changed.emit(_report())
    qtbot.waitUntil(lambda: h.context.tasks.pending() == 0)
    assert len(h.transport.calls) == 1 and not h.calls.refresh


def test_shutdown_during_desktop_install(
    desktop_update: _Desktop, qtbot: QtBot
) -> None:
    h = desktop_update
    h.widget.install_button.click()
    qtbot.waitUntil(lambda: len(h.transport.calls) == 1)
    h.transport.calls[0].finish((11, _TARGET))
    qtbot.waitUntil(lambda: len(h.transport.calls) == 2)
    install = h.transport.calls[1]
    files = install.arguments[1]
    assert isinstance(files, list)
    path = Path(files[0])
    h.widget.stop_download()
    assert path.exists()
    install.finish()
    qtbot.waitUntil(lambda: h.context.tasks.pending() == 0)
    assert not path.exists() and h.original.exists()
    assert not h.calls.refresh
