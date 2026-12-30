"""What every screen shares: data, background reads and saves, and actions.

`AppContext` holds the last settings snapshot, engine status and dependency
report, the run records, and the task runner. Screens read the last values
and listen to the signals; every read and save runs in a task.
"""

import io
import os
import subprocess
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import replace
from threading import Event
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import (
    QFileSystemWatcher,
    QObject,
    QProcessEnvironment,
    QTimer,
    Signal,
)
from PySide6.QtWidgets import QDialog, QWidget

from ember import choices, db, paths, terminals, updates
from ember import deps as dependencies
from ember.app.flows import FlowsModel
from ember.app.runs import BACKSTOP_MS, RunsModel
from ember.app.tasks import TaskRunner
from ember.app.widgets import RunCommandDialog
from ember.engines import status
from ember.runs import core as run_core

if TYPE_CHECKING:
    from ember.app.updater import Updater

SETTINGS_SETTLE_MS = 1_000
"""How long after a change the settings are read once more. SQLite writes a
commit to its log before other connections can see it."""

STALE_TITLE = "Settings changed elsewhere."
"""The first line of the alert shown after a save refused as stale."""

STALE_TEXT = "This screen now shows the new values. Make your change again."
"""The rest of that alert."""


def _start_detached(argv: list[str], env: Mapping[str, str]) -> None:
    subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        env=dict(env),
    )


def _attach(env: Mapping[str, str], run_id: str) -> tuple[int, str]:
    out, err = io.StringIO(), io.StringIO()
    core = run_core.Core(env, quiet=True, out=out, err=err)
    code = core.execute(lambda: core.attach(run_id))
    return code, err.getvalue().strip()


class AppContext(QObject):
    """The app's shared state and actions."""

    settings_changed = Signal(dict)
    """A new settings snapshot was read."""

    settings_failed = Signal(str)
    """The settings could not be read, with what happened and what to do."""

    stale = Signal()
    """A save was refused because the settings changed elsewhere; the new
    snapshot was read first."""

    error = Signal(str)
    """An action failed, with what happened and what to do."""

    engines_changed = Signal(dict)
    """New engine status was read."""

    engines_failed = Signal(str)
    """Engine status could not be read."""

    deps_changed = Signal(object)
    """A new dependency report was read."""

    deps_failed = Signal(str)
    """The dependency report could not be read."""

    ember_checked = Signal(object)
    """The Ember row from a fresh index check, or the reason the read failed."""

    screen_requested = Signal(str)
    """A screen asked the window to show another screen."""

    visible_changed = Signal(bool)
    """The window was shown or hidden."""

    autostart_reason_changed = Signal(object)
    """The autostart entry was written or removed: why it could not be, or
    `None`."""

    def __init__(
        self,
        env: Mapping[str, str],
        *,
        tasks: TaskRunner | None = None,
        runs: RunsModel | None = None,
        flows: FlowsModel | None = None,
        parent: QObject | None = None,
    ) -> None:
        """Create the context; nothing is read until asked.

        Args:
            env: The environment every read and command uses.
            tasks: The task runner; `None` creates one on the global pool.
            runs: The run model; `None` creates one.
            flows: The flow and panel model; `None` creates an inactive one.
            parent: The parent object.
        """
        super().__init__(parent)
        self.env = env
        self.updater: Updater | None = None
        self.tasks = TaskRunner(parent=self) if tasks is None else tasks
        self.runs = RunsModel(env, self.tasks, parent=self) if runs is None else runs
        self.flows = (
            FlowsModel(env, self.tasks, parent=self) if flows is None else flows
        )
        self.runs.turn_failed.connect(self._turn_failed)
        self._settings: dict[str, Any] | None = None
        self._engines: dict[str, status.EngineStatus] | None = None
        self._deps: dependencies.DepsReport | None = None
        self._engines_busy = False
        self._engines_queued = False
        self._deps_busy = False
        self._deps_queued: bool | None = None
        self._deps_reading_settings = False
        self._force_opencode = False
        self._updates_on = False
        self._updates_disabled = Event()
        self.settings_changed.connect(self._track_update_setting)
        self._visible = False
        self._autostart_reason: str | None = None
        self._save_queue: deque[
            tuple[
                dict[str, object] | list[str],
                Callable[[dict[str, Any]], None] | None,
                Callable[[dict[str, Any] | Exception], None] | None,
                int | None,
            ]
        ] = deque()
        self._saving = False
        self._settings_reads = 0
        self._settings_unread = False
        self._settings_check_queued = False
        self._settings_watcher = QFileSystemWatcher(self)
        self._settings_watcher.directoryChanged.connect(self._settings_path_changed)
        self._settings_watcher.fileChanged.connect(self._settings_path_changed)
        self._settings_timer = QTimer(self)
        self._settings_timer.setSingleShot(True)
        self._settings_timer.timeout.connect(self._settings_timeout)

    # Settings

    def settings_ready(self) -> bool:
        """Return whether a settings snapshot was read."""
        return self._settings is not None

    def settings(self) -> dict[str, Any]:
        """Return the last snapshot with key defaults; empty before the first."""
        return {} if self._settings is None else self._settings

    def setting(self, name: str) -> Any:  # noqa: ANN401 - settings are typed per key
        """Return a setting's answer from the last snapshot.

        Args:
            name: A key of `choices.KEYS`.

        Returns:
            The value in effect, or `None` before the first snapshot.
        """
        answer = self.settings().get("answers", {}).get(name)
        return None if answer is None else answer.get("value")

    def reload_settings(self, done: Callable[[], None] | None = None) -> None:
        """Read the settings again in a task and emit `settings_changed`.

        Args:
            done: Called after `settings_changed` when the read succeeds.
        """
        self._read_settings(done, None)

    def watch_settings(self) -> None:
        """Follow settings changes other programs make, such as `emb choices`.

        Call this before the first read, so no change falls between the two.
        The settings are read at each change, once more when the change has
        settled, and every `BACKSTOP_MS` for a change the watch missed. Only a
        new generation is published, so a claim that takes no one-time choice
        redraws nothing. The app's own saves publish their snapshot
        themselves; a change seen during one is read after it.
        """
        self._watch_settings_files()
        self._settings_timer.start(BACKSTOP_MS)

    def _settings_path_changed(self, path: str) -> None:
        # A file that was replaced or deleted is watched again by the check.
        if path in self._settings_watcher.files():
            self._settings_watcher.removePath(path)
        self._settings_timer.start(SETTINGS_SETTLE_MS)
        self._check_settings()

    def _settings_timeout(self) -> None:
        self._settings_timer.start(BACKSTOP_MS)
        self._check_settings()

    def _check_settings(self) -> None:
        """Read the settings for a change made elsewhere.

        The read waits for a save or another settings read in flight.
        """
        if self._saving or self._settings_reads:
            self._settings_check_queued = True
            return
        self._settings_check_queued = False
        self._watch_settings_files()
        self._read_settings(
            None, None, publish=self._publish_new_generation, repeat_error=False
        )

    def _run_queued_check(self) -> None:
        if self._settings_check_queued:
            self._check_settings()

    def _watch_settings_files(self) -> None:
        """Watch the database, its write-ahead log and their folder.

        A commit can stay in the log while another connection is open. The
        folder's watch sees the files come and go; until it exists, its
        nearest parent is watched.
        """
        database = paths.settings_db_path(self.env)
        files = (database, database.with_name(database.name + "-wal"))
        wanted = {str(next(p for p in database.parents if p.is_dir()))}
        wanted.update(str(path) for path in files if path.is_file())
        watcher = self._settings_watcher
        watched = {*watcher.files(), *watcher.directories()}
        if gone := watched - wanted:
            watcher.removePaths(sorted(gone))
        if new := wanted - watched:
            watcher.addPaths(sorted(new))

    def _read_settings(
        self,
        done: Callable[[], None] | None,
        after: Callable[[Exception | None], None] | None,
        *,
        publish: Callable[[dict[str, Any], dict[str, Any] | None], None] | None = None,
        repeat_error: bool = True,
    ) -> None:
        """Read settings and pass the read error or `None` to `after`.

        `publish` receives the snapshot and the one held when the read began;
        without it the snapshot is always published. Without `repeat_error` a
        failure that follows another failure is not reported again.
        """
        previous = self._settings
        self._settings_reads += 1

        def finished(error: Exception | None) -> None:
            """Notify the completion callback, then run a check that waited."""
            try:
                if after is not None:
                    after(error)
            finally:
                self._settings_reads -= 1
                self._run_queued_check()

        def loaded(snapshot: dict[str, Any]) -> None:
            """Publish the snapshot and notify the read's callbacks."""
            try:
                if publish is None:
                    self._publish_settings(snapshot)
                else:
                    publish(snapshot, previous)
                if done is not None:
                    done()
            finally:
                finished(None)

        def failed(error: Exception) -> None:
            """Report the read failure and notify its completion callback."""
            report = repeat_error or not self._settings_unread
            self._settings_unread = True
            if report:
                self.settings_failed.emit(
                    f"Ember could not read its settings: {error}. "
                    "Try again; if this keeps happening, check the settings "
                    "database's folder."
                )
            finished(error)

        self.tasks.run(self._settings_snapshot, loaded, failed)

    def _publish_settings(self, snapshot: dict[str, Any]) -> None:
        self._settings = snapshot
        self._settings_unread = False
        self.settings_changed.emit(snapshot)

    def _publish_new_generation(
        self, snapshot: dict[str, Any], previous: dict[str, Any] | None
    ) -> None:
        """Publish a new generation, or the first snapshot after a failed read.

        A save in flight publishes its own snapshot, so the check waits for it.
        """
        if self._saving:
            self._settings_check_queued = True
        elif self._settings_unread or snapshot["generation"] != self.settings().get(
            "generation"
        ):
            self._publish_changed_settings(snapshot, previous)

    def _publish_changed_settings(
        self, snapshot: dict[str, Any], previous: dict[str, Any] | None
    ) -> None:
        """Publish a changed snapshot unless a newer one arrived meanwhile."""
        current = self.settings()
        if self._settings is not previous and (
            (snapshot["generation"] or 0) <= (current.get("generation") or 0)
        ):
            return
        if self._settings_unread or snapshot != current:
            self._publish_settings(snapshot)

    def _settings_snapshot(self) -> dict[str, Any]:
        """Read the snapshot and each key's environment-dependent default."""
        snapshot = choices.snapshot(env=self.env)
        snapshot["defaults"] = {
            key: spec.default(self.env) for key, spec in choices.KEYS.items()
        }
        return snapshot

    def setting_changed(self, key: str) -> bool:
        """Compare the saved value with its default from the same read task."""
        snapshot = self.settings()
        saved = snapshot.get("settings", {})
        defaults = snapshot.get("defaults", {})
        return key in saved and key in defaults and saved[key] != defaults[key]

    def clear_settings(
        self,
        keys: list[str],
        done: Callable[[dict[str, Any]], None] | None = None,
        *,
        result: Callable[[dict[str, Any] | Exception], None] | None = None,
    ) -> None:
        """Clear saved keys through the save queue, with save_settings callbacks.

        Args:
            keys: Standing settings to return to their defaults.
            done: Called with the new snapshot after the clear succeeds.
            result: Called once with the new snapshot or the clear's exception.
        """
        self._save_queue.append((list(keys), done, result, None))
        if not self._saving:
            self._next_save()

    def save_settings(
        self,
        values: dict[str, object],
        done: Callable[[dict[str, Any]], None] | None = None,
        *,
        result: Callable[[dict[str, Any] | Exception], None] | None = None,
        expect_generation: int | None = None,
    ) -> None:
        """Save standing settings in a task, one save at a time.

        A save asked for while another is in flight waits for it, then is
        sent with the generation of the snapshot read after it. On success
        the new snapshot is read, `settings_changed` is emitted and `done`
        is called with it, followed by `result`. A save refused as stale drops
        the saves waiting behind it and reloads the settings. Each affected
        save's `result` receives the stale error in queue order, then `stale`
        is emitted if the reload succeeded. Saves queued during that reload
        run afterwards. Any other failure emits `error` and calls `result`
        with the exception. The next waiting save runs even if a callback
        raises.

        Args:
            values: Key to typed value.
            done: Called with the new snapshot after this save succeeds.
            result: Called once with the new snapshot or this save's exception.
            expect_generation: Require this exact snapshot generation even if
                the save is queued, for values derived from that snapshot.
        """
        self._save_queue.append((values, done, result, expect_generation))
        if not self._saving:
            self._next_save()

    def _next_save(self) -> None:
        """Send the next save and deliver its callbacks before advancing."""
        if not self._save_queue:
            self._saving = False
            self._run_queued_check()
            return
        self._saving = True
        values, done, result, expect = self._save_queue.popleft()
        env = self.env
        if expect is None:
            expect = self.settings().get("generation")

        def save() -> dict[str, Any]:
            """Write this save and read its new snapshot."""
            if isinstance(values, list):
                choices.clear_settings(values, expect_generation=expect, env=env)
            else:
                choices.set_settings(values, expect_generation=expect, env=env)
            return self._settings_snapshot()

        def saved(snapshot: dict[str, Any]) -> None:
            """Publish the snapshot and call both success callbacks."""
            self._publish_settings(snapshot)
            try:
                try:
                    if done is not None:
                        done(snapshot)
                finally:
                    if result is not None:
                        result(snapshot)
            finally:
                self._next_save()

        def failed(error: Exception) -> None:
            """Report this save's error and finish every refused save."""
            if isinstance(error, db.StaleGenerationError):
                affected = [result, *(entry[2] for entry in self._save_queue)]
                self._save_queue.clear()

                def reloaded(read_error: Exception | None) -> None:
                    """Notify refused saves after the reload, then resume saves."""
                    callback_error: Exception | None = None
                    try:
                        for callback in affected:
                            if callback is not None:
                                try:
                                    callback(error)
                                except Exception as exc:
                                    if callback_error is None:
                                        callback_error = exc
                        if callback_error is not None:
                            raise callback_error
                    finally:
                        try:
                            if read_error is None:
                                self.stale.emit()
                        finally:
                            self._next_save()

                self._read_settings(None, reloaded)
                return
            try:
                if isinstance(error, choices.InvalidChoiceError):
                    self.error.emit(f"The setting was not saved: {error}")
                elif isinstance(error, db.DatabaseBusyError):
                    self.error.emit(
                        "The setting was not saved: the settings database is busy. "
                        "Try again."
                    )
                else:
                    self.error.emit(
                        f"The setting was not saved: {error}. Try again; if this "
                        "keeps happening, check the settings database's folder."
                    )
                if result is not None:
                    result(error)
            finally:
                self._next_save()

        self.tasks.run(save, saved, failed)

    # Engines

    def engines(self) -> dict[str, status.EngineStatus] | None:
        """Return the last engine status, or `None` before the first read."""
        return self._engines

    def refresh_engines(self) -> None:
        """Check every engine in a task and emit `engines_changed`.

        A refresh asked for while one runs follows it once.
        """
        if self._engines_busy:
            self._engines_queued = True
            return
        self._engines_busy = True
        env = self.env

        def loaded(result: dict[str, status.EngineStatus]) -> None:
            self._engines = result
            self._engines_done()
            self.engines_changed.emit(result)

        def failed(error: Exception) -> None:
            self._engines_done()
            self.engines_failed.emit(f"Ember could not check the engines: {error}")

        self.tasks.run(lambda: status.read(env, refresh=True), loaded, failed)

    def _engines_done(self) -> None:
        self._engines_busy = False
        if self._engines_queued:
            self._engines_queued = False
            self.refresh_engines()

    def _turn_failed(self, _engine: str) -> None:
        self.refresh_engines()

    # Dependencies

    def deps(self) -> dependencies.DepsReport | None:
        """Return the last dependency report, or `None` before the first."""
        return self._deps

    def deps_refreshing(self) -> bool:
        """Return whether a dependency read is in flight or waiting."""
        return self._deps_busy

    def updates_enabled(self) -> bool:
        """Return whether a settings snapshot enables Ember update checks."""
        return self._updates_on

    def _track_update_setting(self) -> None:
        enabled = self.setting("updates.check") == "on"
        if enabled != self._updates_on:
            self._updates_disabled.set()
            self._updates_disabled = Event()
            self._updates_on = enabled

    def refresh_deps(self, check_now: bool, *, force_opencode: bool = False) -> None:
        """Read the dependency report in a task and emit `deps_changed`.

        Args:
            check_now: Read installed versions and newest versions when due.
                Re-read the standing settings before checking Ember. Otherwise
                show the cached reads only.
            force_opencode: On a live check, refresh the shared OpenCode release
                after a stale Desktop offer, even if the cached version is fresh.
        """
        if check_now and force_opencode:
            self._force_opencode = True
        if self._deps_busy:
            # A full check still reading settings can serve this request too.
            if not self._deps_reading_settings:
                self._deps_queued = bool(self._deps_queued) or check_now
            return
        self._deps_busy = True
        if check_now and self.settings_ready():
            self._deps_reading_settings = True
            self._read_settings(
                None, self._deps_settings_read, publish=self._publish_changed_settings
            )
        else:
            self._read_deps(check_now, True)

    def _deps_settings_read(self, error: Exception | None) -> None:
        if error is not None and self.updates_enabled():
            self.ember_checked.emit(f"Could not read update settings: {error}")
        self._read_deps(check_now=True, settings_current=error is None)

    def _read_deps(self, check_now: bool, settings_current: bool) -> None:
        self._deps_reading_settings = False
        env = self.env
        enabled = settings_current and self.updates_enabled()
        disabled = self._updates_disabled
        check_ember = enabled and check_now
        # Consume the request when the live read starts, including queued reads.
        force_opencode = check_now and self._force_opencode
        if force_opencode:
            self._force_opencode = False
        previous = self._settings
        turned_off: dict[str, Any] | None = None

        def fetch(url: str, timeout: float) -> str:
            nonlocal turned_off
            if url == updates.PACKAGES_URL:
                # The installed-package lookup may have run since the first
                # snapshot. Check for an external write and for an app save.
                if not disabled.is_set():
                    try:
                        snapshot = self._settings_snapshot()
                    except db.DatabaseError as error:
                        raise dependencies.ReadError(
                            f"Could not read update settings: {error}"
                        ) from error
                    if snapshot["answers"]["updates.check"]["value"] != "on":
                        turned_off = snapshot
                if disabled.is_set() or turned_off is not None:
                    raise dependencies.ReadError("Ember update checks are off.")
            return dependencies.fetch_text(url, timeout)

        def read() -> dependencies.DepsReport:
            include_ember = enabled and not disabled.is_set()
            forced = ("ember",) if check_ember and include_ember else ()
            if force_opencode:
                forced += ("opencode",)
            return dependencies.read(
                env,
                installed=check_now,
                newest="due" if check_now else "never",
                exclude=() if include_ember else ("ember",),
                force_newest=forced,
                fetch=fetch,
            )

        def loaded(report: dependencies.DepsReport) -> None:
            if turned_off is not None:
                self._publish_changed_settings(turned_off, previous)
            skipped_ember = not self.updates_enabled() or turned_off is not None
            if skipped_ember and "ember" in report.installed_read_at:
                report = replace(
                    report,
                    components=tuple(
                        row for row in report.components if row.id != "ember"
                    ),
                    installed_read_at={
                        k: v
                        for k, v in report.installed_read_at.items()
                        if k != "ember"
                    },
                    newest_read_at={
                        k: v for k, v in report.newest_read_at.items() if k != "ember"
                    },
                )
            self._deps = report
            self._deps_done()
            self.deps_changed.emit(report)
            if check_ember and not skipped_ember and not disabled.is_set():
                ember = next(
                    (row for row in report.components if row.id == "ember"), None
                )
                if ember is not None:
                    self.ember_checked.emit(ember)

        def failed(error: Exception) -> None:
            self._deps_done()
            self.deps_failed.emit(
                f"Ember could not read its dependencies: {error}. "
                "Reinstall Ember if this keeps happening."
            )
            if check_ember and not disabled.is_set():
                self.ember_checked.emit(str(error))

        self.tasks.run(read, loaded, failed)

    def _deps_done(self) -> None:
        self._deps_busy = False
        queued, self._deps_queued = self._deps_queued, None
        if queued is not None:
            self.refresh_deps(queued)

    # Actions

    def preview_orphan_close(
        self,
        run_id: str,
        done: Callable[[run_core.OrphanClosePreview], None],
        failed: Callable[[Exception], None],
    ) -> None:
        """Read the confirmation details on the task runner."""
        env = self.env

        def refused(error: Exception) -> None:
            self.runs.reload()
            self.flows.reload()
            failed(error)

        self.tasks.run(
            lambda: run_core.Core(env).orphan_close_preview(run_id), done, refused
        )

    def acknowledge_orphan(
        self,
        preview: run_core.OrphanClosePreview,
        done: Callable[[run_core.OrphanCloseReport], None],
        failed: Callable[[Exception], None],
    ) -> None:
        """Close a confirmed orphan, report cleanup warnings and reload."""
        env = self.env

        def close() -> run_core.OrphanCloseReport:
            core = run_core.Core(env, out=io.StringIO(), err=io.StringIO())
            return core.acknowledge_orphan(preview)

        def closed(report: run_core.OrphanCloseReport) -> None:
            self.runs.reload()
            self.flows.reload()
            done(report)

        def refused(error: Exception) -> None:
            self.runs.reload()
            self.flows.reload()
            failed(error)

        self.tasks.run(close, closed, refused)

    def run_command(
        self,
        parent: QWidget,
        command: str,
        *,
        dependency: dependencies.Component | None = None,
        setup: status.EngineStatus | None = None,
    ) -> bool:
        """Ask before running a command in the owner's terminal (design J5).

        On Run in terminal the command starts detached in a new window of
        the `terminal` setting's terminal. A start failure emits `error`.

        Args:
            parent: The dialog's parent.
            command: The shell command.
            dependency: The displayed OpenCode row to revalidate before launch.
            setup: The OpenCode check that supplied a setup command.

        Returns:
            True when the owner chose Run in terminal.
        """

        def current() -> bool:
            if setup is not None:
                return status.setup_current(setup, command, self.env)
            return dependency is None or (
                dependency.command == command
                and dependencies.command_current(dependency, self.env)
            )

        def changed() -> None:
            if setup is not None:
                self.error.emit(
                    "OpenCode changed. Check the Engines screen and try again."
                )
                self.refresh_engines()
                return
            self.error.emit(
                "OpenCode changed. Use Check now in Dependencies and try again."
            )
            self.refresh_deps(check_now=False)

        if not current():
            changed()
            return False
        dialog = RunCommandDialog(command, parent)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        dialog.deleteLater()
        if not accepted:
            return False
        terminal = str(self.setting("terminal") or terminals.KNOWN[0].prefix)
        env = self.env

        def start() -> bool:
            argv = terminals.command_argv(terminal, command)
            if not current():
                return False
            _start_detached(argv, env)
            return True

        def failed(error: Exception) -> None:
            self.error.emit(
                f"The terminal command {terminal!r} could not start: {error}. "
                "Pick another terminal in Settings."
            )

        self.tasks.run(start, lambda started: None if started else changed(), failed)
        return True

    def open_run_terminal(
        self, run_id: str, on_failure: Callable[[], None] | None = None
    ) -> None:
        """Open a terminal window on a run's session, as `emb run --attach`.

        The native process's activation token is consumed for this launch.
        A failure emits `error` with what `emb run` reported, then calls
        `on_failure`.

        Args:
            run_id: The run.
            on_failure: Called after a failure, such as to show the window
                that holds the error.
        """
        env = dict(self.env)
        env.pop("XDG_ACTIVATION_TOKEN", None)
        # Qt's tray adaptor sets the native environment with qputenv.
        token = QProcessEnvironment.systemEnvironment().value("XDG_ACTIVATION_TOKEN")
        os.unsetenv("XDG_ACTIVATION_TOKEN")
        if token:
            env["XDG_ACTIVATION_TOKEN"] = token

        def opened(result: tuple[int, str]) -> None:
            code, text = result
            if code:
                self.error.emit(text or f"Ember could not open {run_id} (exit {code}).")
                if on_failure is not None:
                    on_failure()

        def failed(error: Exception) -> None:
            self.error.emit(f"Ember could not open {run_id}: {error}")
            if on_failure is not None:
                on_failure()

        self.tasks.run(lambda: _attach(env, run_id), opened, failed)

    def show_screen(self, key: str) -> None:
        """Ask the window to show a screen.

        Args:
            key: A key of `ember.app.screens.SCREENS`.
        """
        self.screen_requested.emit(key)

    def visible(self) -> bool:
        """Return whether the window is shown."""
        return self._visible

    def set_visible(self, visible: bool) -> None:
        """Record whether the window is shown and emit `visible_changed`.

        Args:
            visible: The window is shown.
        """
        if visible != self._visible:
            self._visible = visible
            self.visible_changed.emit(visible)

    # Start at login

    def autostart_reason(self) -> str | None:
        """Return why the last autostart change could not be made, or `None`."""
        return self._autostart_reason

    def set_autostart_reason(self, reason: str | None) -> None:
        """Record the result of writing or removing the autostart entry.

        Emits `autostart_reason_changed` each time, so a screen can show the
        result of the change it asked for.

        Args:
            reason: Why the entry could not be written or removed, or `None`.
        """
        self._autostart_reason = reason
        self.autostart_reason_changed.emit(reason)
