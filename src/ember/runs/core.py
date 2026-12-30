"""Single worker runs: start, turns, commits and the commands on a run.

The core owns the run record, the worktree and branch, commits, exits and
the tmux session. A driver from `ember.engines` owns the engine's command
line and how its replies are read.

An editing run works in its own worktree, `worktrees/<id>` in Ember's data
folder (`ember.paths.worktree_path`), outside every repository, on the branch
`ember/<engine>/<id>` cut from the named checkout's `HEAD`. The run record
keeps the worktree's resolved path. A read-only run works in a writable
detached worktree and has no commit step. Closing it removes its clean
worktree. An incomplete checkout advance protects ignored files from removal.
The core never pushes, merges, rebases or deletes a branch.
"""

import contextlib
import difflib
import fcntl
import hashlib
import json
import os
import secrets
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from types import FrameType
from typing import Any, TextIO

from ember import (
    choices,
    citations,
    db,
    engines,
    holds,
    paths,
    prepare,
    processes,
    sandbox,
    scopes,
    tmux,
)
from ember.engines import Driver, LaunchSpec, TurnOutcome, models, status
from ember.engines.opencode2 import DeliveryUncertainError
from ember.runs import announcements, exits, record, steps, worktrees
from ember.runs.record import Run

POLL_SECONDS = 1.0
"""Seconds between two observations of a turn."""

STALL_MINUTES = 10.0
"""Minutes without a change on the session's screen before a waiting command
stops with exit 124."""

WAIT_END_SECONDS = 30.0
"""Seconds a turn has to end after the core interrupts its provider wait."""

HANDOVER_HEADING = "\n## Work already done\n"
"""The heading that starts the note of `HANDOVER`."""

HANDOVER = """

## Work already done

An earlier worker, run {run} ({engine} {model}), started this task and stopped
after a provider error. Its commits are in your branch.
`git log --oneline {base}..HEAD` lists them and `git diff {base}..HEAD` shows
the work. Read that work first and check it against the task. Then finish
the task. Keep what is correct and do not redo it.
"""
"""The note added to the brief of a run that continues another run's branch."""

SUBJECT_LIMIT = 72
"""The longest commit subject taken from the brief, before ` (turn <n>)`."""

INCOMPLETE_REASONS = ("sign-in failure", "engine failure", "provider error", "no reply")
"""The reasons in the subject of a commit of an incomplete turn."""

GIT_TIMEOUT = 120
"""Seconds each git command may take."""

SUPPLIED_FILES = 2000
"""The most files under a run's read paths read for quoted diagnostics."""

SUPPLIED_BYTES = 1024 * 1024
"""The largest read-path file, in bytes, read for quoted diagnostics."""

HOOK_REFUSAL_NAME = "hook-refusal.txt"
"""The full stdout and stderr of the run's refused commit."""

LAUNCH_NAME = "launch.sh"
"""The script in a run's folder that the run's tmux session runs.

tmux refuses a command longer than its message size, about 16 KiB, and a
sandboxed command holds the whole deny list, so the session runs this
script, which holds the command, instead.
"""

HOOK_OUTPUT_LINES = 200
HOOK_OUTPUT_BYTES = 64 * 1024

BRIEF_LINE = "Brief from the lead for Ember run {id}."
"""The first line of the first message, above the brief."""

GIT_RULE = (
    "You may run git commands that only read, such as `git log`, "
    "`git show`, `git diff`, `git status` and `git blame`. Run no git command "
    "that changes the index, a tracked file's state, a branch or a ref: Ember "
    "commits your edits on its run branch at the end of each turn."
)
"""The git rule of an editing run."""

READ_ONLY_GIT_RULE = (
    "This is a read-only run. You may run git commands that only read. Change "
    "nothing in git: Ember commits nothing from this run."
)
"""The git rule of a read-only run."""

GIT_RULE_PRECEDENCE = "This rule holds over any git instruction in the brief below."
"""The sentence that ends the git rule in the first message."""

REPLY_MARK = "--- reply ---"
"""The line above the reply text in a turn's output."""

LIVE = "live"
DEAD = "dead"
MISSING = "missing"
SESSION_STATES = (LIVE, DEAD, MISSING)
"""The values of `session_state` in `--status`."""

DriverLoader = Callable[[str], Driver]
_Session = tuple[str, int | None]


class RunError(Exception):
    """An exit of `emb run`, with its message and the context of its line."""

    def __init__(
        self, code: int, message: str, variant: str | None = None, **context: object
    ) -> None:
        """Keep the exit code, the line's variant and its placeholders.

        Args:
            code: The exit code.
            message: What happened.
            variant: Which of the exit's lines in `ember.runs.exits`.
            **context: Values for the line's placeholders.
        """
        super().__init__(message)
        self.code = code
        self.variant = variant
        self.context = context


@dataclass(frozen=True)
class OrphanClosePreview:
    """The run, ownership and session observed for an owner's confirmation."""

    run: Run
    parent: record.ParentState
    session: _Session | None
    refusal: RunError | None = None

    @property
    def reason(self) -> str:
        """Return why the parent no longer holds this run."""
        if self.parent.status == "done":
            return f"The parent {self.parent.command} is done."
        if self.parent.status is not None:
            return (
                f"The parent {self.parent.command} no longer lists this run "
                "for collection."
            )
        if self.parent.id is not None:
            return "The parent record is missing and its starting process has ended."
        return "The parent process has ended."


@dataclass(frozen=True)
class OrphanCloseReport:
    """Process warnings from the close and file warnings from this cleanup."""

    shutdown_warnings: tuple[str, ...]
    cleanup_warnings: tuple[str, ...]


def abandon_start(run: Run, *, dry_run: bool = False) -> Run:
    """Fail an abandoned start while its command and record locks are held.

    Args:
        run: The reloaded record. A starting run with its command lock held
            by this caller has no active start process.
        dry_run: Return the failed record without saving it or ending processes.

    Returns:
        The failed record, or the unchanged run when it is no longer starting.
    """
    if run.status != record.STARTING:
        return run
    message = "abandoned worktree preparation during run start"
    preparation = run.preparation
    if preparation is not None:
        pid, start = preparation.get("pid"), preparation.get("start")
        if not dry_run and pid is not None and start is not None:
            prepare.end_group(pid, start)
        if preparation["state"] == "running":
            preparation = {
                **preparation,
                "state": "interrupted",
                "exit": None,
                "seconds": max(0.0, time.time() - run.updated_at),
                "left_behind": [],
                "message": message,
            }
    now = time.time()
    failed = replace(
        run,
        status=record.FAILED,
        preparation=preparation,
        last_exit=exits.PREPARATION_FAILED,
        last_reason=message,
        last_start_failure=True,
        last_variant=None,
        updated_at=now,
        ended_at=now,
    )
    if not dry_run:
        record.save(failed)
    return failed


def _session_details(run_id: str, env: Mapping[str, str]) -> _Session:
    """Read a session and its live pane PID, propagating probe failures."""
    if not tmux.exists(run_id, env=env, strict=True):
        return MISSING, None
    pid = tmux.pane_pid(run_id, env=env)
    return (DEAD, None) if pid is None else (LIVE, pid)


def worktree_removal_reason(run: Run, *, strict_session: bool = False) -> str | None:
    """Return why a run's worktree must stay, or None when removal is allowed.

    Removal callers hold the run command and record locks and reload the
    record before checking. Read-only collected turns have no commit step.
    With `strict_session`, require confirmation that the pane is absent or dead.
    """
    if run.status not in (record.CLOSED, record.FAILED):
        return "not ended"
    if run.turn_state == record.SENT and not (
        run.status == record.CLOSED and run.read_only and run.detached
    ):
        return f"turn {run.turn} of {run.id} is sent or delivery is uncertain"
    if run.turn_state == record.COLLECTED and not run.read_only:
        return f"turn {run.turn} of {run.id} is collected but not committed"
    try:
        live = (
            _session_details(run.id, run.env)[0] == LIVE
            if strict_session
            else tmux.exists(run.id, env=run.env)
            and not tmux.pane_dead(run.id, env=run.env)
        )
        if live:
            return f"session of {run.id} is still running"
    except (tmux.TmuxError, paths.RuntimeDirError, OSError) as error:
        return f"cannot verify session of {run.id} has ended: {error}"
    return None


@dataclass(frozen=True)
class StartOptions:
    """The options of a new run."""

    engine: str
    """`codex`, `opencode` or `claude`."""

    dir: str
    """A folder inside the git checkout to work on."""

    task_file: str
    """The brief."""

    model: str | None = None
    """The model; `None` takes it from Team."""

    effort: str | None = None
    """The effort; `None` takes it from Team or the driver."""

    read_only: bool = False
    """The run edits nothing."""

    read: tuple[str, ...] = ()
    """Paths the run may read, in addition to the `sandbox.read` setting."""

    trailers: tuple[str, ...] = ()
    """Trailer lines added to each commit."""

    claim: str | None = None
    """The claim id Team is read with."""

    window: bool = False
    """Open a terminal window on the session."""

    base: str | None = None
    """A saved commit for a read-only run; `None` uses the checkout's HEAD."""

    fallback_avoid: tuple[tuple[str, str], ...] = ()
    """`(engine, model)` pairs a fallback for this run must not use, such as
    the model that wrote the work a review reads."""

    continue_run: str | None = None
    """An earlier editing run whose branch the new run is cut from, with a
    note about its work added to the brief; `None` starts from the base."""

    fallback_from: str | None = None
    """The run that a provider error ended and that this run replaces. Its
    worker, and those of the runs it replaced, are not used again."""

    dry_run: bool = False
    """Check inputs and resolve the worker without starting anything."""

    as_json: bool = False
    """Print a dry run's worker as JSON."""

    parent: dict[str, Any] | None = None
    """The starting command from `record.parent()`; `None` for `emb run` itself."""

    announce: str | None = None
    """During a preview, tell the lead's conversation why this worker fits."""

    benchmark_cost: str | None = None
    """The saved benchmark series and cost metric used for the choice."""

    owner_choice: bool = False
    """The owner directly chose this model for the job."""

    retry_of: str | None = None
    """The run whose failed preparation this start retries."""

    include_standing_read: bool = True
    """Use the `sandbox.read` setting for this run."""


@dataclass(frozen=True)
class ReviewFollowUp:
    """The saved inputs for one automatic flow review turn."""

    flow: str
    previous_turn: int
    previous_head: str
    head: str


class ReviewUnavailableError(Exception):
    """The reviewed turn is settled, but a follow-up cannot use its checkout."""


@dataclass(frozen=True)
class WorkerSelection:
    """A resolved worker and the source of its model and effort."""

    engine: str
    model: str
    effort: str | None
    model_source: str
    effort_source: str
    row: str
    screen: str = "Team"
    speed: str | None = None

    def line(self) -> str:
        """Return the worker's announce line."""
        source = self.model_source
        if self.effort_source != self.model_source:
            source = f"model: {self.model_source}, effort: {self.effort_source}"
        speed = f" · {self.speed}" if self.speed else ""
        return (
            f"{self.screen}, {self.row}: {self.engine} {self.model} · "
            f"{self.effort or 'default'}{speed} ({source})"
        )


def _first_line(text: str) -> str:
    for line in text.splitlines():
        if line.strip():
            return line.strip()[:200]
    return ""


def brief_subject(brief: str) -> str:
    """Return the subject line of a brief.

    Args:
        brief: The brief text.

    Returns:
        Its first non-empty line, without trailing white space; empty when
        the brief has none.
    """
    for line in brief.splitlines():
        if line.strip():
            return line.rstrip()
    return ""


def commit_subject(subject: str, turn: int, incomplete: str | None = None) -> str:
    """Return the commit subject of a turn.

    Args:
        subject: The brief's first line.
        turn: The turn number.
        incomplete: Why the turn did not end with a reply, one of
            `INCOMPLETE_REASONS`; `None` for a turn that did.

    Returns:
        The subject cut to 72 characters, with ` (turn <n>)` after turn 1, or
        with ` (turn <n>, incomplete: <reason>)` for an incomplete turn.
    """
    text = subject[:SUBJECT_LIMIT]
    if incomplete:
        return f"{text} (turn {turn}, incomplete: {incomplete})"
    return text if turn <= 1 else f"{text} (turn {turn})"


def incomplete_reason(outcome: TurnOutcome) -> str | None:
    """Return why an ended turn is incomplete.

    Args:
        outcome: The turn's outcome, `done` or `failed`.

    Returns:
        `provider error` (exit 73), `sign-in failure` (69), `engine failure`
        (71) or `no reply` (80); `None` for a turn that ended with a reply.
    """
    if outcome.state == engines.FAILED:
        if outcome.provider_error:
            return "provider error"
        if outcome.signed_out:
            return "sign-in failure"
        return "engine failure"
    return None if outcome.reply else "no reply"


def _outcome_exit(outcome: TurnOutcome) -> int:
    """Return the engine result's exit before commit handling."""
    return {
        None: exits.OK,
        "provider error": exits.PROVIDER_ERROR,
        "sign-in failure": exits.UNAVAILABLE,
        "engine failure": exits.ENGINE_FAILED,
        "no reply": exits.NO_REPLY,
    }[incomplete_reason(outcome)]


def first_message(run_id: str, brief: str, *, read_only: bool) -> str:
    """Return the first message of a run: the attributed brief under the git rule.

    Args:
        run_id: The run id.
        brief: The brief text.
        read_only: Whether the run is read-only.

    Returns:
        The line identifying the run, the run's git rule and
        the brief, separated by blank lines.
    """
    rule = READ_ONLY_GIT_RULE if read_only else GIT_RULE
    return f"{BRIEF_LINE.format(id=run_id)}\n\n{rule} {GIT_RULE_PRECEDENCE}\n\n{brief}"


def _walk_files(root: Path) -> Iterator[Path]:
    """Yield regular files at or under `root`, without following symlinks."""
    try:
        info = root.lstat()
    except OSError:
        return
    if stat.S_ISREG(info.st_mode):
        yield root
        return
    if not stat.S_ISDIR(info.st_mode):
        return
    for folder, names, files in os.walk(root):
        names.sort()
        for name in sorted(files):
            path = Path(folder) / name
            with contextlib.suppress(OSError):
                if stat.S_ISREG(path.lstat().st_mode):
                    yield path


class Core:
    """Runs `emb run` commands for one environment."""

    def __init__(
        self,
        env: Mapping[str, str] | None = None,
        *,
        load_driver: DriverLoader | None = None,
        stall_minutes: float = STALL_MINUTES,
        quiet: bool = False,
        poll_seconds: float | None = None,
        out: TextIO | None = None,
        err: TextIO | None = None,
        admit: Callable[[Run], None] | None = None,
        prepare_stop: threading.Event | None = None,
    ) -> None:
        """Set up the core.

        Args:
            env: The environment; `None` reads `os.environ`.
            load_driver: Returns the driver for an engine; `None` for
                `ember.engines.load_driver`.
            stall_minutes: Minutes with no change on the screen before a
                waiting command exits 124.
            quiet: Print only the run id, worker and each turn's summary.
            poll_seconds: Seconds between observations; `None` for
                `POLL_SECONDS`.
            out: Standard output; `None` for `sys.stdout`.
            err: Standard error; `None` for `sys.stderr`.
            admit: Called after preparation, immediately before admitting the
                first session. Raise RunError to refuse admission.
            prepare_stop: Interrupt preparation when set.
        """
        self.env: Mapping[str, str] = os.environ if env is None else env
        self.load_driver = load_driver or (
            lambda name: engines.load_driver(name, self.env)
        )
        self.stall_seconds = stall_minutes * 60
        self.quiet = quiet
        self.poll_seconds = POLL_SECONDS if poll_seconds is None else poll_seconds
        self.out = out
        self.err = err
        self.admit = admit
        self.prepare_stop = prepare_stop
        self.last_run_id: str | None = None
        self.start_session_attempted = False
        self.status_next: str | None = None
        self.status_owner: list[str] = []
        self.printed_owner: set[str] = set()
        self.last_error: RunError | None = None

    # Output

    def _say(self, text: str) -> None:
        print(text, file=self.out or sys.stdout, flush=True)

    def _warn(self, text: str) -> None:
        print(text, file=self.err or sys.stderr, flush=True)
        if text.startswith("owner:"):
            self.printed_owner.add(text)

    def execute(self, action: Callable[[], int]) -> int:
        """Run one command and turn its failure into an exit.

        A failure prints `emb run: <message>` and the exit's line on standard
        error.

        Args:
            action: The command.

        Returns:
            The exit code.
        """
        self.last_error = None
        self.last_run_id = None
        self.printed_owner.clear()
        try:
            return action()
        except RunError as error:
            self.last_error = error
            self._warn(f"emb run: {error}")
            text = exits.line(error.code, error.variant, **error.context)
            run_id = error.context.get("run") or self.last_run_id
            run = None
            if isinstance(run_id, str):
                with contextlib.suppress(record.RecordError):
                    run = record.load(run_id, self.env)
            if run is not None:
                if error.code == exits.PREPARATION_FAILED:
                    text = exits.line(
                        error.code,
                        log=shlex.quote(
                            str(
                                (run.preparation or {}).get(
                                    "log", run.folder / "prepare.log"
                                )
                            )
                        ),
                        retry=steps.retry_start(run),
                    )
                if run.last_exit == error.code or (text and text.startswith("owner:")):
                    run = self._record_exit(
                        run,
                        error.code,
                        str(error),
                        # The record keeps the failure's own variant; the
                        # fallback line is derived from the owner's list.
                        last_variant=run.last_variant
                        if error.variant == "fallback"
                        else error.variant,
                        last_start_failure=run.last_start_failure,
                    )
                if text and text.startswith("owner:"):
                    run = self._wait_owner(run, text)
                run = self._owner_state(run)
            if text and not (
                text.startswith("next:") and run is not None and run.owner_wait
            ):
                self._warn(text)
            return error.code
        except KeyboardInterrupt:
            self._warn("emb run: interrupted")
            exits.emit(exits.INTERRUPTED, "starting", stream=self.err or sys.stderr)
            return exits.INTERRUPTED
        except Exception as error:  # noqa: BLE001
            self._warn(f"emb run: unexpected error: {type(error).__name__}: {error}")
            exits.emit(exits.UNEXPECTED, stream=self.err or sys.stderr)
            return exits.UNEXPECTED

    # Tools

    def _which(self, name: str) -> str | None:
        return shutil.which(name, path=self.env.get("PATH", os.defpath))

    def _git(self, cwd: str | Path, *args: str) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                ["git", "-C", str(cwd), *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                stdin=subprocess.DEVNULL,
                env=dict(self.env),
                timeout=GIT_TIMEOUT,
            )
        except subprocess.TimeoutExpired as error:
            raise RunError(
                exits.UNEXPECTED, f"git {args[0]} timed out after {GIT_TIMEOUT}s"
            ) from error
        except OSError as error:
            raise RunError(
                exits.UNAVAILABLE, f"git cannot run: {error}", "git"
            ) from error

    def _git_out(self, cwd: str | Path, *args: str) -> str | None:
        result = self._git(cwd, *args)
        return result.stdout.strip() if result.returncode == 0 else None

    def repository_common(self, top: str | Path) -> Path:
        """Resolve the common Git folder, including from a linked worktree."""
        common = self._git_out(
            top, "rev-parse", "--path-format=absolute", "--git-common-dir"
        )
        if not common:
            raise RunError(exits.NOT_A_CHECKOUT, f"cannot find the git folder of {top}")
        return Path(common).resolve()

    def _session_state(self, run_id: str) -> str:
        try:
            if not tmux.exists(run_id, env=self.env):
                return MISSING
            return DEAD if tmux.pane_dead(run_id, env=self.env) else LIVE
        except tmux.TmuxError, paths.RuntimeDirError:
            return MISSING

    @contextlib.contextmanager
    def _turn_lock(self, run_id: str, variant: str | None = None) -> Iterator[None]:
        try:
            root = paths.runtime_dir(self.env)
            folder = paths.ensure_private_dir(root / "locks", root=root)
            fd = paths.open_private_file(folder / f"{run_id}.lock")
        except paths.RuntimeDirError as error:
            raise RunError(
                exits.UNAVAILABLE,
                f"cannot open the lock of {run_id}: {error}",
                "runtime",
            ) from error
        except OSError as error:
            raise RunError(
                exits.UNEXPECTED, f"cannot open the lock of {run_id}: {error}"
            ) from error
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise RunError(
                    exits.REFUSED,
                    f"another emb run command is working on {run_id}",
                    variant,
                    run=run_id,
                ) from error
            yield
        finally:
            # A concurrent fork may retain the open file description until exec.
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    def _load(self, run_id: str) -> Run:
        try:
            run = record.load(run_id, self.env)
            self.last_run_id = run.id
            return run
        except record.RecordMissingError as error:
            raise RunError(exits.USAGE, f"no run {run_id}", "no_run") from error
        except record.RecordError as error:
            raise RunError(exits.UNEXPECTED, str(error)) from error

    def _driver(self, engine: str) -> Driver:
        try:
            return self.load_driver(engine)
        except engines.DriverMissingError as error:
            raise RunError(
                exits.UNAVAILABLE, str(error), "driver", engine=engine
            ) from error

    @contextlib.contextmanager
    def _engine_calls(self, run: Run, variant: str | None = None) -> Iterator[None]:
        """Translate driver, tmux and runtime folder failures into run exits."""
        try:
            yield
        except engines.ProjectTrustError as error:
            raise RunError(
                exits.UNAVAILABLE, str(error), "trust", dir=error.root, run=run.id
            ) from error
        except engines.DriverError as error:
            raise RunError(
                exits.ENGINE_FAILED,
                f"{run.id}: {error}",
                None if isinstance(error, DeliveryUncertainError) else variant,
                run=run.id,
            ) from error
        except paths.RuntimeDirError as error:
            raise RunError(
                exits.UNAVAILABLE, f"{run.id}: {error}", "runtime", run=run.id
            ) from error
        except tmux.TmuxError as error:
            raise RunError(
                exits.SESSION_GONE, f"{run.id}: {error}", variant, run=run.id
            ) from error

    def _update(self, run: Run, **changes: object) -> Run:
        try:
            return record.update(run, changes)
        except record.RunClosedError as error:
            raise RunError(
                exits.SESSION_GONE, f"{run.id} was closed", run=run.id
            ) from error

    def _record_exit(
        self, run: Run, code: int, message: str | None, **changes: object
    ) -> Run:
        """Record an exit; a closed run keeps its record."""
        try:
            return record.update(
                run,
                {
                    "last_variant": None,
                    "last_start_failure": False,
                    **changes,
                    "last_exit": code,
                    "last_reason": message,
                },
            )
        except record.RunClosedError, record.RecordError:
            return run

    # Settings and selection

    def _settings(self, claim: str | None) -> dict[str, Any]:
        try:
            reply = choices.read(claim, env=self.env)
        except choices.InvalidChoiceError as error:
            raise RunError(exits.USAGE, str(error), "claim") from error
        except db.DatabaseError as error:
            raise RunError(exits.UNEXPECTED, str(error), "database") from error
        if claim is not None and reply["claim"]["status"] in ("gone", "unknown"):
            raise RunError(
                exits.USAGE,
                f"claim {claim} is {reply['claim']['status']}",
                "claim",
            )
        return reply

    def _check_connected(self, engine: str, *, cache: bool = True) -> None:
        held = status.preflight_cache(engine, self.env)
        if held is None and cache:
            held = status.read(self.env)
        item = status.check(engine, self.env) if held is None else held[engine]
        if item.connected:
            return
        fix = next(
            (req.fix for req in item.requirements if not req.met and req.fix), None
        )
        raise RunError(
            exits.UNAVAILABLE,
            f"{engine} is not connected: {item.reason or item.state}",
            "fix" if fix else None,
            engine=engine,
            fix=fix,
        )

    def _select(
        self,
        options: StartOptions,
        settings: Mapping[str, Any],
    ) -> tuple[Driver, WorkerSelection]:
        """Return the driver and resolved worker, including option sources."""
        engine = options.engine
        answers = settings["answers"]
        if answers[f"engine.{engine}"]["value"] != "on":
            raise RunError(
                exits.USAGE, f"{engine} is switched off", "engine_off", engine=engine
            )
        self._check_connected(engine, cache=not options.dry_run)
        driver = self._driver(engine)
        name = "single.reviewer" if options.read_only else "single.writer"
        menu = settings["menu"]
        row: Mapping[str, Any] | None = None if menu is None else menu[name]
        model = options.model
        model_source = name if model is None else "--model"
        if (
            model is not None
            and row is not None
            and row.get("engine") == "claude"
            and row.get("run_as") == "subagent"
        ):
            # A subagent row is never read by emb run.
            row = None
        if model is None:
            if row is None:
                errors = "; ".join(settings["errors"]) or "not valid"
                raise RunError(
                    exits.USAGE,
                    f"the settings cannot be read: {errors}",
                    "menu",
                    row=name,
                )
            if row["state"] != "set":
                raise RunError(
                    exits.USAGE,
                    f"menu row {name} is {row['state']}: {row['reason']}",
                    "auto" if row["state"] == choices.AUTO else "menu",
                    row=name,
                )
            if row["engine"] != engine:
                raise RunError(
                    exits.USAGE,
                    f"menu row {name} names {row['engine']}, not {engine}",
                    "menu",
                    row=name,
                )
            if engine == "claude" and row["run_as"] == "subagent":
                raise RunError(
                    exits.USAGE,
                    f"menu row {name} runs as a subagent inside Claude Code, "
                    "not through emb run",
                    "subagent",
                )
            model = str(row["model"])
        effort = options.effort
        effort_source = "--effort" if effort is not None else model_source
        if (
            effort is None
            and row is not None
            and row["state"] == "set"
            and row["engine"] == engine
            and row["model"] == model
        ):
            effort = row["effort"]
            if effort is not None:
                effort_source = name
        if effort is None:
            effort = driver.default_effort(model)
        return driver, WorkerSelection(
            engine=engine,
            model=model,
            effort=effort,
            model_source=model_source,
            speed=choices.codex_speed(answers, model) if engine == "codex" else None,
            effort_source=effort_source,
            row="Single tasks Reviewer" if options.read_only else "Single tasks Writer",
        )

    @staticmethod
    def _check_worker_effort(driver: Driver, worker: WorkerSelection) -> None:
        """Check that the driver accepts the resolved effort."""
        effort = worker.effort
        if effort is not None and not driver.valid_effort(effort):
            raise RunError(
                exits.USAGE, f"{worker.engine} does not take the effort {effort!r}"
            )

    # Checkout and worktree

    @contextlib.contextmanager
    def _worktree_lock(self, common: Path) -> Iterator[None]:
        """Serialize worktree registration, listing and removal per repository."""
        with contextlib.ExitStack() as stack:
            try:
                stack.enter_context(paths.worktree_lock(common, self.env))
            except paths.RuntimeDirError as error:
                raise RunError(exits.UNAVAILABLE, str(error), "runtime") from error
            except OSError as error:
                raise RunError(
                    exits.UNEXPECTED,
                    f"cannot open the worktree lock of {common}: {error}",
                ) from error
            yield

    def _checkouts(self, top: str) -> tuple[Path | None, list[Path]]:
        """Return the main checkout, if non-bare, and every working checkout."""
        result = self._git(top, "worktree", "list", "--porcelain", "-z")
        if result.returncode:
            raise RunError(
                exits.WORKTREE_FAILED,
                f"git worktree list failed in {top}: {_first_line(result.stderr)}",
                dir=top,
            )
        blocks = [
            [item for item in block.split("\0") if item]
            for block in result.stdout.split("\0\0")
        ]
        blocks = [block for block in blocks if block]
        first = blocks[0] if blocks else []
        if not first or not first[0].startswith("worktree "):
            raise RunError(
                exits.WORKTREE_FAILED,
                f"the repository of {top} has no main checkout",
                dir=top,
            )
        found = [
            Path(block[0].removeprefix("worktree "))
            for block in blocks
            if block[0].startswith("worktree ") and "bare" not in block
        ]
        main = None if "bare" in first else Path(first[0].removeprefix("worktree "))
        return main, found

    def _worktree_path(self, run_id: str, checkouts: list[Path], common: Path) -> Path:
        """Return a new run's worktree path, outside every repository folder.

        Raises:
            RunError: The worktree folder is inside a checkout of the
                repository or its common git folder (69).
        """
        worktree = paths.worktree_path(run_id, self.env)
        try:
            paths.check_worktree_path(worktree, [*checkouts, common], self.env)
        except paths.WorktreeDirError as error:
            setting = paths.worktree_setting(self.env)
            raise RunError(
                exits.UNAVAILABLE,
                str(error),
                "fix",
                fix=f"set {setting} so that {paths.worktrees_dir(self.env)} is "
                "outside every git checkout",
            ) from error
        return worktree

    def _create_worktree(self, run: Run, main: Path) -> None:
        try:
            paths.ensure_worktrees_dir(self.env)
        except (OSError, ValueError) as error:
            raise RunError(
                exits.WORKTREE_FAILED,
                f"cannot create the worktree folder "
                f"{paths.worktrees_dir(self.env)}: {error}",
                dir=str(main),
            ) from error
        assert run.base is not None
        mode = ("--detach",) if run.read_only else ("-b", str(run.branch))
        assert run.common is not None
        with self._worktree_lock(Path(run.common or run.repo)):
            result = self._git(
                main, "worktree", "add", "-q", *mode, run.worktree, run.base
            )
        if result.returncode:
            raise RunError(
                exits.WORKTREE_FAILED,
                f"git worktree add failed for {run.worktree}: "
                f"{_first_line(result.stderr)}",
                dir=str(main),
            )

    # Sandbox

    def _sandbox_provider(self, engine: str) -> str:
        try:
            return sandbox.method(engine, self.env)
        except db.DatabaseError as error:
            raise RunError(exits.UNEXPECTED, str(error), "database") from error

    def _require_sandbox(self, engine: str, provider: str) -> None:
        """Refuse with 69 a sandboxed run whose `bwrap` is missing or blocked."""
        if provider == sandbox.NONE:
            return
        try:
            sandbox.require(engine, self.env)
        except (sandbox.SandboxError, paths.RuntimeDirError) as error:
            raise RunError(
                exits.UNAVAILABLE,
                f"the {engine} sandbox cannot start: {error}",
                "bwrap",
                engine=engine,
            ) from error

    def _sandboxed(self, spec: LaunchSpec, run: Run, common: Path) -> LaunchSpec:
        """Wrap a driver's command in the run's sandbox.

        A Claude command keeps the driver's argv; its program wraps each
        turn. Detached review worktrees are writable; legacy read-only source
        checkouts retain filesystem protection.
        """
        if run.sandbox == sandbox.NONE or run.engine == "claude":
            return spec
        worktree = Path(run.worktree)
        program = spec.binary or (spec.argv[0] if spec.argv else None)
        binary = self._which(program) if program else None
        if run.engine == "codex":
            options = sandbox.codex_args(
                worktree,
                common,
                run.read_effective,
                read_only=run.read_only and not run.detached,
                network=run.network,
                temporary=paths.run_tmp_dir(run.id, self.env),
                env=self.env,
            )
            env_vars = dict(spec.env)
            try:
                _, folder = sandbox.codex_bwrap(Path(binary or spec.argv[0]), self.env)
            except sandbox.SandboxError as error:
                raise RunError(
                    exits.UNAVAILABLE, str(error), "bwrap", engine=run.engine
                ) from error
            if folder is not None:
                path = env_vars.get("PATH", self.env.get("PATH", os.defpath))
                env_vars["PATH"] = f"{folder}{os.pathsep}{path}"
            return replace(
                spec, argv=(spec.argv[0], *options, *spec.argv[1:]), env=env_vars
            )
        argv = sandbox.opencode_wrap(
            spec.argv,
            worktree=worktree,
            common=common,
            read=run.read_effective,
            read_only=run.read_only and not run.detached,
            binary=None if binary is None else Path(binary),
            env=self.env,
        )
        return replace(spec, argv=tuple(argv))

    def _check_foreign(self, run: Run, driver: Driver, variant: str) -> None:
        """Refuse with 75 a session holding messages Ember did not send."""
        with self._engine_calls(run, variant):
            found = driver.foreign_input(run)
        if found:
            raise RunError(
                exits.REFUSED,
                f"the session of {run.id} holds messages Ember did not send "
                f"({found}); the lead asks the owner before going on",
                "foreign",
                run=run.id,
            )

    # Read-only snapshots

    def _snapshot(self, worktree: str) -> dict[str, list[str | None]]:
        result = self._git(
            worktree, "status", "--porcelain=v1", "-z", "--untracked-files=all"
        )
        if result.returncode:
            return {}
        entries = result.stdout.split("\0")
        state: dict[str, list[str | None]] = {}
        index = 0
        while index < len(entries):
            entry = entries[index]
            index += 1
            if len(entry) < 4:
                continue
            code, name = entry[:2], entry[3:]
            names = [name]
            if code[0] in "RC" and index < len(entries):
                names.append(entries[index])
                index += 1
            for item in names:
                state[item] = [code, _hash(Path(worktree) / item)]
        return state

    def _snapshot_path(self, run: Run, turn: int) -> Path:
        return run.folder / f"turn-{turn}.status.json"

    def _save_snapshot(self, run: Run, turn: int) -> None:
        state = self._snapshot(run.worktree)
        record.write_private(self._snapshot_path(run, turn), json.dumps(state))

    def _changed(self, run: Run) -> list[str]:
        try:
            before = json.loads(self._snapshot_path(run, run.turn).read_text())
        except OSError, ValueError:
            before = {}
        after = self._snapshot(run.worktree)
        return sorted(
            name for name in {*before, *after} if before.get(name) != after.get(name)
        )

    # Start

    def start(self, options: StartOptions) -> int:
        """Check and preview a worker, or start a run and wait for its first turn.

        The command lock is held before the run record exists, throughout
        preparation and session admission, until the first turn finishes.
        The run folder is published with its brief and initial record together.

        Args:
            options: The run's options.

        Returns:
            The exit code.

        Raises:
            RunError: The run cannot start, or its first turn did not end
                with exit 0.
        """
        self.last_run_id = None
        self.start_session_attempted = False
        fallback = self._start_source(options.fallback_from, "--fallback-from")
        named_retry = self._start_source(options.retry_of, "--retry-of")
        source = named_retry or fallback
        task_paths = (options.task_file,) if source is None else ()
        for name in (options.dir, *task_paths, *options.read):
            if not os.path.exists(name):
                raise RunError(exits.NO_INPUT, f"{name} does not exist")
        try:
            task_file = Path(options.task_file).resolve()
            brief = task_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            if source is not None:
                raise RunError(
                    exits.REFUSED,
                    f"cannot read {options.task_file}: {error}",
                    "start_source",
                    source=source.id,
                ) from error
            raise RunError(
                exits.NO_INPUT, f"cannot read {options.task_file}: {error}"
            ) from error
        subject = brief_subject(brief)
        if not subject:
            raise RunError(exits.USAGE, f"the brief {options.task_file} is empty")
        for trailer in options.trailers:
            if not trailer.strip() or "\n" in trailer:
                raise RunError(exits.USAGE, f"--trailer {trailer!r} is not one line")
        if self._which("git") is None:
            raise RunError(exits.UNAVAILABLE, "git is not on PATH", "git")
        if self._which("tmux") is None:
            raise RunError(exits.UNAVAILABLE, "tmux is not on PATH", "tmux")
        folder = Path(options.dir).resolve()
        top = self._git_out(folder, "rev-parse", "--show-toplevel")
        if not top:
            raise RunError(exits.NOT_A_CHECKOUT, f"{folder} is not in a git checkout")
        common = self.repository_common(top)
        retry = self._preparation_retry(options, task_file, top, common, named_retry)
        if fallback is not None:
            self._check_fallback_source(
                options, task_file, top, common, fallback, retry
            )
            self._check_fallback_worker(options, fallback)
        try:
            preparation_command = prepare.lookup(common, env=self.env)
        except prepare.PreparationError as error:
            raise RunError(
                exits.UNAVAILABLE,
                str(error),
                "fix",
                fix="repair the worktree.prepare setting or the checkout named above",
            ) from error
        settings = self._settings(options.claim)
        origin = self._selection_origin(options, settings, retry)
        automatic = origin == record.SELECTION_AUTO
        if options.announce is not None and not automatic:
            raise RunError(
                exits.USAGE, "--announce needs Let the lead choose for this job"
            )
        select_settings = settings if fallback is None else {**settings, "menu": None}
        with (
            models.without_cache_writes(saved_only=automatic)
            if automatic or options.dry_run
            else contextlib.nullcontext()
        ):
            driver, worker = self._select(options, select_settings)
            if automatic:
                self._check_routing_worker(worker, settings["answers"])
            self._check_worker_effort(driver, worker)
            if not automatic and fallback is None:
                redirected = self._held_replacement(options, settings, worker)
                if redirected is not None:
                    options = redirected
                    driver, worker = self._select(options, settings)
                    self._check_worker_effort(driver, worker)
        engine = options.engine
        if engine == "codex":
            self.check_codex_trust(common.parent)
        if options.base is not None and not options.read_only:
            raise RunError(exits.USAGE, "a saved base requires a read-only run")
        base = self._git_out(
            top, "rev-parse", "-q", "--verify", f"{options.base or 'HEAD'}^{{commit}}"
        )
        base_branch = self._git_out(top, "symbolic-ref", "-q", "--short", "HEAD")
        if options.continue_run is not None:
            earlier, base = self._continued(options, top, common)
            base_branch = earlier.base_branch
            first = earlier
            # The note's diff starts at the base of the first run of the chain.
            for _ in range(choices.FALLBACK_LIMIT):
                if first.continues is None:
                    break
                try:
                    first = record.load(first.continues, self.env)
                except record.RecordError:
                    break
            # A saved brief of an earlier continued run already ends with a note.
            brief = brief.split(HANDOVER_HEADING)[0].rstrip() + HANDOVER.format(
                run=earlier.id,
                engine=earlier.engine,
                model=earlier.model,
                base=first.base,
            )
        with self._worktree_lock(common):
            main_checkout, checkouts = self._checkouts(top)
        main = Path(top) if options.read_only else main_checkout
        if main is None or not main.is_dir():
            raise RunError(
                exits.WORKTREE_FAILED,
                f"the repository of {top} has no main checkout"
                if main is None
                else f"the main checkout {main} of {top} does not exist",
                dir=top,
            )
        if base is None:
            raise RunError(
                exits.WORKTREE_FAILED,
                f"{top} has no commit to start from"
                if options.base is None
                else f"{top} does not have the saved commit {options.base}",
                dir=top,
            )
        marker = None
        if automatic and (options.announce is not None or not options.dry_run):
            assert options.claim is not None
            decision = announcements.fingerprint(worker, top, base, brief)
            try:
                if options.announce is not None:
                    marker = announcements.prepare(
                        options.claim,
                        decision,
                        worker,
                        options.announce,
                        options.benchmark_cost,
                        settings["answers"],
                        self.env,
                    )
                else:
                    announcements.require_posted(options.claim, decision, self.env)
            except (
                announcements.AnnouncementError,
                OSError,
                paths.RuntimeDirError,
            ) as error:
                raise RunError(exits.REFUSED, str(error), "announcement") from error
        if options.dry_run:
            if options.as_json:
                output = asdict(worker)
                if marker is not None:
                    output["announcement"] = marker
                self._say(json.dumps(output))
            else:
                self._say(worker.line())
                if marker is not None:
                    self._say(marker)
            return exits.OK
        run_id = record.new_id(engine)
        worktree = str(self._worktree_path(run_id, checkouts, common))
        branch = None if options.read_only else f"ember/{engine}/{run_id}"
        provider = self._sandbox_provider(engine)
        answers = settings["answers"]
        read = tuple(str(Path(path).resolve()) for path in options.read)
        standing = (
            answers["sandbox.read"]["value"] if options.include_standing_read else ()
        )
        read_effective = tuple(dict.fromkeys([*standing, *read]))
        brief = citations.append_sources(brief, read_effective)
        self._create_run_tmp(run_id, provider)
        try:
            self._check_kept(engine, provider, worktree, common, read_effective)
            self._check_codex_config(engine, provider, worktree, common)
            self._require_sandbox(engine, provider)
            self._create_worker_cache(provider)
        except BaseException:
            if provider == sandbox.CODEX:
                paths.remove_run_tmp_dir(run_id, self.env)
            raise
        now = time.time()
        with self._turn_lock(run_id):
            run = Run(
                id=run_id,
                engine=engine,
                capacity_retries=int(answers["provider.capacity_retries"]["value"]),
                capacity_wait=int(answers["provider.capacity_wait"]["value"]),
                model=worker.model,
                effort=worker.effort,
                speed=worker.speed,
                read_only=options.read_only,
                detached=options.read_only,
                scoped=scopes.available(self.env),
                repo=top,
                main=str(main_checkout) if main_checkout is not None else None,
                common=str(common),
                worktree=worktree,
                branch=branch,
                base=base,
                base_branch=base_branch,
                sandbox=provider,
                network=answers["worker.network"]["value"] == "on",
                read=read,
                read_effective=read_effective,
                trailers=tuple(options.trailers),
                claim=options.claim,
                status=record.STARTING,
                turn=0,
                turn_state=None,
                reply=None,
                expected_head=None,
                started_at=now,
                updated_at=now,
                ended_at=None,
                last_exit=None,
                last_reason=None,
                commits=(),
                subject=subject,
                parent=options.parent,
                continues=options.continue_run,
                fallback_from=options.fallback_from,
                selection_origin=origin,
                folder=record.run_dir(run_id, self.env),
                env=self.env,
            )
            if preparation_command:
                run = replace(run, start_argv=self._start_argv(run, options))
            started = time.monotonic()
            try:
                with paths.create_record_dir(
                    run.folder, root=paths.state_dir(self.env)
                ) as temporary:
                    record.write_private(temporary / record.BRIEF_NAME, brief)
                    record.save(replace(run, folder=temporary))
            except BaseException:
                if provider == sandbox.CODEX:
                    paths.remove_run_tmp_dir(run_id, self.env)
                raise
            try:
                self.last_run_id = run.id
                self._say(f"run {run_id}")
                self._warn(worker.line())
                if not run.scoped:
                    self._warn(
                        "WARNING: no usable systemd user session; "
                        "detached processes may outlive the run"
                    )
                if run.read_only:
                    short_base = (
                        self._git_out(top, "rev-parse", "--short", base) or base[:12]
                    )
                    for name in self._snapshot(top):
                        self._warn(
                            f"WARNING: read-only run {run.id} "
                            f"does not see uncommitted {name} (reads {short_base})"
                        )
                run, window = self._launch(
                    run,
                    driver,
                    brief,
                    options,
                    settings,
                    common,
                    main,
                    preparation_command=preparation_command,
                    admit=self.admit,
                    stop=self.prepare_stop,
                )
            except RunError as error:
                _close_quietly(driver, run)
                run = self._record_exit(
                    run,
                    error.code,
                    str(error),
                    last_variant=error.variant,
                    status=record.FAILED,
                    last_start_failure=True,
                )
                if error.code == exits.PROVIDER_ERROR:
                    # The engine could not reach its provider before the brief.
                    self._hold(run, "outage")
                    shown, fallback = steps.shown_variant(run)
                    if fallback is not None:
                        raise RunError(
                            error.code, str(error), shown, run=run.id, fallback=fallback
                        ) from error
                raise
            except KeyboardInterrupt as error:
                _close_quietly(driver, run)
                self._record_exit(
                    run,
                    exits.INTERRUPTED,
                    "interrupted",
                    status=record.FAILED,
                    last_start_failure=True,
                    last_variant="starting",
                )
                raise RunError(
                    exits.INTERRUPTED,
                    f"interrupted before {run_id} took its brief",
                    "starting",
                    run=run_id,
                ) from error
            except Exception as error:
                _close_quietly(driver, run)
                failure = _start_failure(run, error)
                self._record_exit(
                    run,
                    failure.code,
                    str(failure),
                    last_variant=failure.variant,
                    status=record.FAILED,
                    last_start_failure=True,
                )
                raise failure from error
            return self._turn(run, driver, started, window)

    def _start_source(self, run_id: str | None, flag: str) -> Run | None:
        if run_id is None:
            return None
        try:
            return record.load(run_id, self.env)
        except record.RecordError as error:
            raise RunError(
                exits.REFUSED, f"{flag}: {error}", "start_source_missing"
            ) from error

    @staticmethod
    def _same_job(run: Run, options: StartOptions, top: str, common: Path) -> bool:
        return (
            run.claim == options.claim
            and run.read_only == options.read_only
            and Path(run.repo).resolve() == Path(top).resolve()
            and (run.common is None or Path(run.common).resolve() == common)
        )

    def _preparation_retry(
        self,
        options: StartOptions,
        task_file: Path,
        top: str,
        common: Path,
        named: Run | None,
    ) -> Run | None:
        """Identify a retry by its saved record or by its legacy brief path."""
        run = named
        if run is None:
            if (
                options.parent is not None
                or task_file.name != record.BRIEF_NAME
                or task_file.parent.parent != paths.runs_dir(self.env).resolve()
            ):
                return None
            try:
                run = record.load(task_file.parent.name, self.env)
            except record.RecordError:
                return None
        if (
            run.last_exit == exits.PREPARATION_FAILED
            and run.status in (record.FAILED, record.CLOSED)
            and run.turn == 0
            and run.turn_state is None
            and run.parent is None
            and options.parent is None
            and self._same_job(run, options, top, common)
            and task_file == (run.folder / record.BRIEF_NAME).resolve()
        ):
            return run
        if named is not None:
            raise RunError(
                exits.REFUSED,
                f"--retry-of {run.id} is not a failed preparation for this "
                "checkout, claim, role and saved brief",
                "start_source",
                source=run.id,
            )
        return None

    def _check_fallback_source(
        self,
        options: StartOptions,
        task_file: Path,
        top: str,
        common: Path,
        source: Run,
        retry: Run | None,
    ) -> None:
        """Bind the fallback to the failed job before rewriting the brief."""
        if retry is None:
            matches_brief = task_file == (source.folder / record.BRIEF_NAME).resolve()
        else:
            # A preparation retry uses its own saved copy of the job's brief.
            matches_brief = (
                retry.fallback_from == source.id
                and retry.continues == options.continue_run
            )
        if (
            options.parent is not None
            or not self._same_job(source, options, top, common)
            or not matches_brief
        ):
            raise RunError(
                exits.REFUSED,
                f"--fallback-from {source.id} does not match this checkout, "
                "claim, role and saved brief",
                "start_source",
                source=source.id,
            )

    def _check_fallback_worker(self, options: StartOptions, source: Run) -> None:
        fallback = steps.applicable_fallback(source)
        if fallback is None:
            message = f"{source.id} has no applicable provider fallback"
        elif (
            options.engine,
            options.model,
            options.effort,
            options.continue_run,
        ) != (fallback.engine, fallback.model, fallback.effort, fallback.continue_run):
            message = f"the start does not match the current fallback for {source.id}"
        else:
            return
        raise RunError(exits.REFUSED, message, "start_source", source=source.id)

    def _selection_origin(
        self, options: StartOptions, settings: Mapping[str, Any], retry: Run | None
    ) -> str | None:
        """Determine who selects the worker under the current single-run policy."""
        if options.parent is not None:
            return None
        if options.fallback_from is not None:
            return record.SELECTION_FALLBACK
        if options.owner_choice:
            return record.SELECTION_OWNER
        if options.claim is None:
            return record.SELECTION_DIRECT

        name = "single.reviewer" if options.read_only else "single.writer"
        menu = settings["menu"]
        row = menu[name] if menu is not None else None
        if row is not None and row["state"] == choices.AUTO:
            return record.SELECTION_AUTO
        if retry is not None:
            self._check_retry_policy(options, retry, name, row)
        elif (
            options.model is not None
            and not options.dry_run
            and announcements.pending(options.claim, self.env)
        ):
            raise RunError(
                exits.REFUSED, f"{name} no longer lets the lead choose", "routing"
            )
        return record.SELECTION_DIRECT

    def _check_retry_policy(
        self,
        options: StartOptions,
        retry: Run,
        name: str,
        row: Mapping[str, Any] | None,
    ) -> None:
        if row is not None and row["state"] == "ask":
            raise RunError(
                exits.REFUSED, f"{name} now asks the owner to choose", "retry_ask"
            )
        if row is None or row["state"] != "set" or row["run_as"] == "subagent":
            raise RunError(
                exits.REFUSED,
                f"{name} has no fixed CLI worker for this retry",
                "routing",
            )
        use_row = options.model is None and options.effort is None
        model = retry.model if options.model is None else options.model
        matches_row = (
            retry.selection_origin != record.SELECTION_AUTO
            and model == row["model"]
            and options.effort in (None, row["effort"])
        )
        saved = retry.start_argv
        # The worker options in _start_argv follow the task-file path.
        saved_effort_override = (
            retry.selection_origin == record.SELECTION_DIRECT
            and (retry.engine, retry.model) == (row["engine"], row["model"])
            and options.model is None
            and options.effort is not None
            and options.effort == retry.effort
            and "--task-file" in saved
            and saved[saved.index("--task-file") + 2 :][:2]
            == ("--effort", retry.effort)
        )
        if options.engine == row["engine"] and (
            use_row or matches_row or saved_effort_override
        ):
            return
        current = replace(options, engine=row["engine"], model=None, effort=None)
        preview = shlex.join((*self._start_argv(retry, current), "--dry-run"))
        raise RunError(
            exits.REFUSED,
            f"{name} now uses the fixed Team worker for this retry",
            "retry_fixed",
            preview=preview,
        )

    def _check_routing_worker(
        self,
        worker: WorkerSelection,
        answers: Mapping[str, Mapping[str, Any]],
    ) -> None:
        engine, model, effort = worker.engine, worker.model, worker.effort
        pair = f"{engine}:{model}"
        if not any(
            row["value"] == pair and row["state"] == "set"
            for row in choices.routing_rows(answers)
        ):
            raise RunError(
                exits.REFUSED,
                f"{pair} is not an eligible Routing pool model",
                "routing",
            )
        if holds.find(engine, model, self.env) is not None:
            raise RunError(
                exits.REFUSED, f"{pair} has an active provider hold", "routing"
            )
        if effort is None and engine == "claude":
            return
        advertised = models.saved_efforts(engine, self.env).get(model)
        if advertised is None:
            message = f"there is no saved effort catalogue entry for {pair}"
        elif effort is None and advertised:
            message = f"there is no saved default effort for {pair}; choose an effort"
        elif effort is not None and effort not in advertised:
            message = f"{pair} does not advertise {effort} effort"
        else:
            return
        raise RunError(exits.REFUSED, message, "effort", engine=engine)

    def _held_replacement(
        self,
        options: StartOptions,
        settings: Mapping[str, Any],
        worker: WorkerSelection,
    ) -> StartOptions | None:
        """Return the options of the fallback worker when the worker is held.

        A held model or engine is passed over while its hold lasts, when the
        owner's fallback list names a worker that applies. A panel member
        runs as named.
        """
        if (options.parent or {}).get("command") == "panel":
            return None
        hold = holds.find(worker.engine, worker.model, self.env)
        if hold is None:
            return None
        failed = [(worker.engine, worker.model, hold.kind)]
        row = holds.replacement(
            settings["answers"], failed, avoid=options.fallback_avoid, env=self.env
        )
        if row is None:
            return None
        until = time.strftime("%H:%M", time.localtime(hold.until))
        self._warn(
            f"WARNING: {hold.name()} is held after {hold.kind} until {until}; "
            f"starting {row['engine']} {row['model']} from the fallback list"
        )
        return replace(
            options, engine=row["engine"], model=row["model"], effort=row["effort"]
        )

    def _continued(
        self, options: StartOptions, top: str, common: Path
    ) -> tuple[Run, str | None]:
        """Return the run that `--continue-run` names and its branch tip.

        Raises:
            RunError: 64 when the run is unknown, is read-only, belongs to
                another repository, or the new run is read-only.
        """
        name = options.continue_run or ""
        if options.read_only:
            raise RunError(exits.USAGE, "--continue-run needs an editing run")
        try:
            earlier = record.load(name, self.env)
        except record.RecordError as error:
            raise RunError(exits.USAGE, f"--continue-run: {error}", "no_run") from error
        if earlier.branch is None:
            raise RunError(
                exits.USAGE, f"--continue-run: {name} is read-only and has no branch"
            )
        if earlier.common is not None and Path(earlier.common).resolve() != common:
            raise RunError(
                exits.USAGE, f"--continue-run: {name} belongs to {earlier.repo}"
            )
        tip = self._git_out(
            top, "rev-parse", "-q", "--verify", f"{earlier.branch}^{{commit}}"
        )
        return earlier, tip or None

    def check_codex_trust(self, root: Path) -> None:
        """Refuse an untrusted Codex repository without writing or launching."""
        from ember.engines.codex import CodexDriver

        try:
            CodexDriver(self.env).check_trust(root, self.env)
        except engines.ProjectTrustError as error:
            raise RunError(exits.UNAVAILABLE, str(error), "trust", dir=root) from error

    def _check_kept(
        self,
        engine: str,
        provider: str,
        worktree: str,
        common: Path,
        read: tuple[str, ...],
    ) -> None:
        """Refuse a sandboxed run whose kept path lies inside Ember's folders."""
        if provider == sandbox.NONE:
            return
        cache = paths.worker_cache_dir(self.env)
        try:
            sandbox.check_kept(
                Path(worktree),
                common,
                read,
                env=self.env,
                temporary=(
                    paths.run_tmp_dir(Path(worktree).name, self.env)
                    if provider == sandbox.CODEX
                    else None
                ),
            )
        except sandbox.KeptPathError as error:
            read_paths = {Path(item) for item in read}
            read_paths |= {Path(item).resolve() for item in read}
            if error.path in read_paths:
                fix = f"leave {error.path} out of sandbox.read and --read"
            elif error.path.is_relative_to(paths.worktrees_dir(self.env).resolve()):
                fix = (
                    f"set {paths.worktree_setting(self.env)} so that "
                    f"{paths.worktrees_dir(self.env)} is outside {error.folder}"
                )
            elif error.path in (cache, cache.resolve()):
                fix = f"set XDG_CACHE_HOME so that {cache} is outside {error.folder}"
            else:
                fix = f"move {error.path} out of {error.folder}"
            raise RunError(
                exits.UNAVAILABLE,
                f"the {engine} sandbox cannot start: {error}",
                "fix",
                fix=f"{fix}, or set sandbox.{engine} to off",
            ) from error

    def _create_worker_cache(self, provider: str) -> None:
        """Create the workers' cache folder, or refuse a sandboxed run with 69."""
        if provider == sandbox.NONE:
            return
        try:
            paths.ensure_worker_cache_dir(self.env)
        except (OSError, ValueError) as error:
            folder = paths.worker_cache_dir(self.env)
            raise RunError(
                exits.UNAVAILABLE,
                f"cannot create the workers' cache folder {folder}: {error}",
                "fix",
                fix=f"make {folder} a folder you can write, or set XDG_CACHE_HOME",
            ) from error

    def _check_codex_config(
        self, engine: str, provider: str, worktree: str, common: Path
    ) -> None:
        """Refuse a sandboxed Codex run that a `sandbox_mode` key would undo."""
        if engine != "codex" or provider == sandbox.NONE:
            return
        conflicts = sandbox.codex_config_conflicts(Path(worktree), common, self.env)
        if conflicts:
            files = ", ".join(str(path) for path in conflicts)
            raise RunError(
                exits.UNAVAILABLE,
                f"a sandbox_mode key would turn off the codex sandbox: {files}",
                "sandbox",
                files=files,
            )

    def _create_run_tmp(self, run_id: str, provider: str) -> None:
        """Create a sandboxed Codex run's temporary folder or refuse with 69."""
        if provider != sandbox.CODEX:
            return
        volume = paths.run_tmp_volume()
        if volume is not None and volume.low:
            root = paths.RUN_TMP_ROOT
            inodes = (
                "free inode count unavailable"
                if volume.free_inodes is None
                else f"{volume.free_inodes:,} free inodes"
            )
            raise RunError(
                exits.UNAVAILABLE,
                f"the temporary volume {root} has {volume.free_bytes // 1024**2} MiB "
                f"free ({inodes}, minimum "
                f"{paths.RUN_TMP_MIN_FREE_INODES:,} inodes where reported "
                f"and {paths.RUN_TMP_MIN_FREE_BYTES // 1024**2} MiB)",
                "fix",
                fix=f"free files or space on {root}",
            )
        try:
            paths.ensure_run_tmp_dir(run_id, self.env)
        except (OSError, ValueError) as error:
            folder = paths.run_tmp_dir(run_id, self.env)
            raise RunError(
                exits.UNAVAILABLE,
                f"cannot create the run's temporary folder {folder}: {error}",
                "fix",
                fix=f"ensure {folder} is absent and its parent is writable",
            ) from error

    def _launch(
        self,
        run: Run,
        driver: Driver,
        brief: str,
        options: StartOptions,
        settings: Mapping[str, Any],
        common: Path,
        main: Path | None,
        *,
        preparation_command: str | None = None,
        admit: Callable[[Run], None] | None = None,
        stop: threading.Event | None = None,
    ) -> tuple[Run, str | None]:
        """Create the worktree and session and send the first message."""
        if main is not None:
            self._create_worktree(run, main)
            if preparation_command:
                run = self._prepare(run, preparation_command, stop)
            # The new worktree can hold a tracked .codex/config.toml.
            self._check_codex_config(run.engine, run.sandbox, run.worktree, common)
            if run.read_only and (run.parent or {}).get("command") == "flow":
                assert run.base is not None
                try:
                    worktrees.verify_detached(run, run.base)
                except (OSError, UnicodeError) as error:
                    raise RunError(
                        exits.WORKTREE_FAILED, str(error), dir=run.worktree, run=run.id
                    ) from error
        fallback = self._start_source(run.fallback_from, "--fallback-from")
        if fallback is not None:
            self._check_fallback_worker(options, fallback)
        if run.sandbox == sandbox.NONE:
            self._warn(sandbox.none_warning(run.engine))
        with self._engine_calls(run, "starting"):
            spec = driver.command(
                run, first_message(run.id, brief, read_only=run.read_only)
            )
        if run.sandbox != sandbox.NONE:
            program = spec.binary or (spec.argv[0] if spec.argv else run.engine)
            binary = self._which(run.engine if run.engine == "claude" else program)
            run = self._update(
                run,
                sandbox_paths=sandbox.hidden_snapshot(
                    Path(run.worktree),
                    common,
                    run.read_effective,
                    engine=run.engine,
                    binary=Path(binary) if binary else None,
                    temporary=(
                        paths.run_tmp_dir(run.id, self.env)
                        if run.sandbox == sandbox.CODEX
                        else None
                    ),
                    env=self.env,
                ),
            )
        spec = self._sandboxed(spec, run, common)
        if run.read_only:
            self._save_snapshot(run, 1)
        if admit is not None:
            admit(run)
            if run.engine == "codex":
                self.check_codex_trust(common.parent)
        if spec.first_message is None:
            run = self._turn_sent(
                run, 1, first_message(run.id, brief, read_only=run.read_only)
            )
        launch = run.folder / LAUNCH_NAME
        ready = run.folder / "scope-ready"
        script = f"exec {shlex.join(spec.argv)}\n"
        if run.scoped:
            script = f": > {shlex.quote(str(ready))}\n" + script
        record.write_private(launch, script)
        argv = ("/bin/sh", str(launch))
        if run.scoped:
            argv = scopes.command(run.id, argv)
        # A failed session request can still have reached tmux.
        self.start_session_attempted = True
        try:
            tmux.new_session(
                run.id,
                cwd=spec.cwd,
                argv=argv,
                env_vars=spec.env,
                env=self.env,
            )
        except paths.RuntimeDirError as error:
            raise RunError(
                exits.UNAVAILABLE,
                f"cannot start the session of {run.id}: {error}",
                "runtime",
                run=run.id,
            ) from error
        except tmux.TmuxError as error:
            raise RunError(
                exits.ENGINE_FAILED,
                f"cannot start the session of {run.id}: {error}",
                "starting",
                run=run.id,
            ) from error
        if run.scoped:
            deadline = time.monotonic() + scopes.TIMEOUT
            while not ready.exists():
                if self._session_state(run.id) != LIVE or time.monotonic() >= deadline:
                    raise RunError(
                        exits.ENGINE_FAILED,
                        f"cannot start the scope {scopes.unit(run.id)}",
                        "starting",
                        run=run.id,
                    )
                time.sleep(self.poll_seconds)
        window = self._open_window(run, settings) if options.window else None
        if spec.first_message is not None:
            self._wait_ready(run, driver)
            run = self._turn_sent(
                run, 1, first_message(run.id, brief, read_only=run.read_only)
            )
            with self._engine_calls(run):
                driver.send(run, spec.first_message)
        return run, window

    def _start_argv(self, run: Run, options: StartOptions) -> tuple[str, ...]:
        """Save the caller's options, using a persistent copy of the brief."""
        argv = [
            "emb",
            "run",
            "--engine",
            options.engine,
            "--dir",
            str(Path(options.dir).resolve()),
            "--task-file",
            str(run.folder / record.BRIEF_NAME),
        ]
        for flag, value in (
            ("--model", options.model),
            ("--effort", options.effort),
            ("--claim", options.claim),
            ("--continue-run", options.continue_run),
            ("--fallback-from", options.fallback_from),
            ("--retry-of", run.id if run.parent is None else None),
        ):
            if value is not None:
                argv.extend((flag, value))
        for flag, enabled in (
            ("--read-only", options.read_only),
            ("--window", options.window),
            ("--owner-choice", options.owner_choice),
        ):
            if enabled:
                argv.append(flag)
        for path in options.read:
            argv.extend(("--read", str(Path(path).resolve())))
        for trailer in options.trailers:
            argv.extend(("--trailer", trailer))
        if self.quiet:
            argv.append("--quiet")
        if self.stall_seconds != STALL_MINUTES * 60:
            argv.extend(("--stall", str(self.stall_seconds / 60)))
        return tuple(argv)

    def _prepare(self, run: Run, command: str, stop: threading.Event | None) -> Run:
        """Persist preparation before waiting, and refuse a failed attempt."""
        log = run.folder / "prepare.log"
        run = self._update(
            run, preparation={"command": command, "state": "running", "log": str(log)}
        )

        def started(pid: int, start: int) -> None:
            nonlocal run
            run = self._update(
                run, preparation={**(run.preparation or {}), "pid": pid, "start": start}
            )

        began = time.monotonic()
        try:
            with _preparation_signals():
                result = prepare.run(
                    command, run.worktree, log, started=started, stop=stop, env=self.env
                )
        except (Exception, KeyboardInterrupt) as error:
            result = prepare.Result(
                "interrupted" if isinstance(error, KeyboardInterrupt) else "failed",
                None,
                time.monotonic() - began,
                str(log),
                [],
                "preparation interrupted"
                if isinstance(error, KeyboardInterrupt)
                else f"preparation failed: {error}",
            )
        run = self._update(
            run, preparation={**(run.preparation or {}), **result.as_dict()}
        )
        if result.state != "ok":
            raise RunError(
                exits.PREPARATION_FAILED,
                f"{run.id}: {result.message or 'preparation failed'}; log: {log}",
                run=run.id,
                log=shlex.quote(str(log)),
                retry=steps.retry_start(run),
            )
        return run

    def _turn_sent(self, run: Run, turn: int, text: str) -> Run:
        self._save_screen_baseline(run, turn)
        record.write_private(run.folder / f"turn-{turn}.prompt.md", text)
        return self._update(
            run,
            status=record.RUNNING,
            turn=turn,
            turn_state=record.SENT,
            owner_wait=(),
            owner_read=(),
            owner_denied=(),
            answered_at=None,
            reply=None,
            expected_head=run.expected_head if run.read_only or turn > 1 else run.base,
        )

    def _save_screen_baseline(self, run: Run, turn: int) -> None:
        """Save the pane before an attempt is delivered, including for recovery."""
        if run.sandbox == sandbox.NONE:
            return
        screen = "" if turn == 1 and run.turn == 0 else None
        with contextlib.suppress(
            engines.DriverError, tmux.TmuxError, OSError, paths.RuntimeDirError
        ):
            screen = self._optional_driver(run.engine).screen(run)
        record.write_private(
            run.folder / f"turn-{turn}.screen.json", json.dumps(screen)
        )

    def _attempt_screen(self, run: Run, driver: Driver) -> str:
        """Return pane lines added since this attempt's delivery boundary."""
        try:
            before = json.loads(
                (run.folder / f"turn-{run.turn}.screen.json").read_text()
            )
        except OSError, ValueError:
            return ""
        # An unknown boundary must not attribute old pane contents to a turn.
        if not isinstance(before, str):
            return ""
        after = driver.screen(run).splitlines()
        comparison = difflib.SequenceMatcher(
            None, before.splitlines(), after, autojunk=False
        )
        return "\n\n".join(
            "\n".join(after[start:end])
            for kind, _, _, start, end in comparison.get_opcodes()
            if kind in ("insert", "replace")
        )

    def _open_window(self, run: Run, settings: Mapping[str, Any]) -> str | None:
        terminal = settings["answers"]["terminal"]["value"]
        try:
            return str(tmux.open_window(run.id, terminal=terminal, env=self.env))
        except (tmux.TmuxError, paths.RuntimeDirError) as error:
            self._warn(f"WARNING: no window for {run.id}: {error}")
            return None

    def _wait_ready(self, run: Run, driver: Driver) -> None:
        last_screen: str | None = None
        last_stable: str | None = None
        last_change = time.monotonic()
        while True:
            try:
                with self._engine_calls(run, "starting"):
                    if driver.ready(run):
                        return
            except RunError:
                self._stop_if_closed(run)
                raise
            state = self._session_state(run.id)
            if state != LIVE:
                self._stop_if_closed(run)
                message = f"the engine of {run.id} exited before it took its brief"
                outage = None
                if state == DEAD:
                    message, outage = self._exit_reason(run, driver, message)
                raise RunError(
                    exits.PROVIDER_ERROR if outage else exits.ENGINE_FAILED,
                    message,
                    "starting",
                    run=run.id,
                )
            last_screen = self._screen_text(run.id, last_screen)
            stable = self._stable_screen(driver, last_screen)
            if stable != last_stable:
                last_stable, last_change = stable, time.monotonic()
                run = self._update(run, last_screen_change_at=time.time())
            elif time.monotonic() - last_change >= self.stall_seconds:
                raise RunError(
                    exits.ENGINE_FAILED,
                    f"the engine of {run.id} did not become ready",
                    "starting",
                    run=run.id,
                )
            time.sleep(self.poll_seconds)

    def _screen_text(self, run_id: str, previous: str | None) -> str | None:
        try:
            return tmux.capture(run_id, env=self.env)
        except tmux.TmuxError, paths.RuntimeDirError:
            return previous

    def _exit_reason(
        self, run: Run, driver: Driver, message: str
    ) -> tuple[str, TurnOutcome | None]:
        """Add a dead engine's last words to a reason and classify them.

        Returns:
            The reason, and the driver's provider outcome with that reason,
            or `None` for an engine failure.
        """
        # Only a fresh capture of the dead pane holds the engine's exit.
        screen = self._screen_text(run.id, None)
        words = driver.exit_words(screen) if screen else None
        if not words:
            return message, None
        message = f"{message}: {words}"
        outcome = driver.exit_outcome(words)
        return message, None if outcome is None else replace(outcome, reason=message)

    def _stable_screen(self, driver: Driver, screen: str | None) -> str | None:
        """Return the screen text that the wait loops compare for changes."""
        return None if screen is None else driver.stable_screen(screen)

    # Turns

    @contextlib.contextmanager
    def _collection(self, run: Run, started: float) -> Iterator[float]:
        """Keep one result and yield a start adjusted by prior collection time."""
        saved = self._saved_outcome(run)
        seconds = saved.get("seconds") or 0.0
        if saved.get("retry_clock") is not None:
            until = time.time()
            marker = self._retry_cancel_path(run)
            if marker.exists():
                until = min(until, marker.stat().st_mtime)
            seconds += max(0, until - saved["retry_clock"])
            saved["retry_clock"] = time.time()
        started -= seconds
        data = {
            **dict.fromkeys(
                ("state", "reason", "provider_error", "signed_out", "incomplete")
            ),
            **saved,
            "exit": None,
            "seconds": time.monotonic() - started,
        }
        self._write_outcome(run, data)
        try:
            yield started
        finally:
            data = self._saved_outcome(run)
            if data.get("exit") is None:
                self._write_outcome(
                    run,
                    {
                        **data,
                        "seconds": time.monotonic() - started,
                        **(
                            {"retry_clock": time.time()}
                            if data.get("retry_clock")
                            else {}
                        ),
                    },
                )

    def _turn(
        self, run: Run, driver: Driver, started: float, window: str | None
    ) -> int:
        """Wait for the current turn, collect it and commit it."""
        with self._collection(run, started) as started:
            try:
                outcome = self._capacity_turn(run, driver, started)
            except KeyboardInterrupt as error:
                saved = self._saved_outcome(run)
                attempts = saved.get("attempts", [])
                if (
                    attempts
                    and not attempts[-1]["sent"]
                    and not attempts[-1]["sending"]
                ):
                    record.write_private(self._retry_cancel_path(run), "cancelled")
                    self._record_exit(
                        run,
                        exits.INTERRUPTED,
                        "capacity resend cancelled",
                        last_variant="retry",
                    )
                    raise RunError(
                        exits.INTERRUPTED,
                        "capacity resend cancelled",
                        "retry",
                        run=run.id,
                    ) from error
                if attempts and attempts[-1]["sending"] and not attempts[-1]["sent"]:
                    message = "capacity retry delivery is uncertain; ask the lead"
                    self._record_exit(
                        run, exits.INTERRUPTED, message, last_variant="uncertain"
                    )
                    raise RunError(
                        exits.INTERRUPTED, message, "uncertain", run=run.id
                    ) from error
                self._record_exit(run, exits.INTERRUPTED, "stopped waiting")
                raise RunError(
                    exits.INTERRUPTED,
                    f"stopped waiting; turn {run.turn} of {run.id} keeps running",
                    run=run.id,
                ) from error
            saved = self._saved_outcome(run)
            attempts = saved.get("attempts", [])
            if attempts and attempts[-1]["sending"] and not attempts[-1]["sent"]:
                # Delivery may have started a worker that is still editing.
                # Keep its work uncommitted until the lead inspects the session.
                seconds = time.monotonic() - started
                self._save_outcome(run, outcome, seconds)
                self._write_outcome(
                    run,
                    {**self._saved_outcome(run), "exit": exits.PROVIDER_ERROR},
                )
                self._record_exit(
                    run,
                    exits.PROVIDER_ERROR,
                    outcome.reason,
                    status=record.FAILED,
                    last_variant="uncertain",
                    owner_wait=(),
                    owner_read=(),
                    owner_denied=(),
                    answered_at=None,
                )
                self._warn_denial_owners(run, exits.PROVIDER_ERROR)
                raise RunError(
                    exits.PROVIDER_ERROR, outcome.reason or "", "uncertain", run=run.id
                )
            return self._finish(run, driver, outcome, started, window)

    def _retry_cancel_path(self, run: Run) -> Path:
        """Return the cancellation marker of this turn's pending resend."""
        return run.folder / f"turn-{run.turn}.retry-cancelled"

    def _attempt(self, sent: bool) -> dict[str, Any]:
        """Make an attempt journal entry before delivery."""
        return {
            "id": secrets.token_hex(12),
            "sent": sent,
            "sending": False,
            "provider_kind": None,
            "result": None,
            "seconds": 0.0,
        }

    def _capacity_turn(self, run: Run, driver: Driver, started: float) -> TurnOutcome:
        """Observe attempts and resend capacity refusals within the saved budget."""
        saved = self._saved_outcome(run)
        attempts = saved.get("attempts")
        if not attempts:
            attempts = [self._attempt(True)]
            attempts[0]["seconds"] = time.monotonic() - started
        self._write_outcome(run, {**saved, "attempts": attempts})
        while True:
            attempt = attempts[-1]
            if not attempt["sent"]:
                previous = self._recovered_outcome(run, None)
                if attempt["sending"]:
                    return TurnOutcome(
                        engines.FAILED,
                        reason="capacity retry delivery is uncertain; ask the lead",
                        provider_error=True,
                        provider_kind="capacity",
                    )
                if self._retry_cancel_path(run).exists():
                    return previous
                deadline = self._saved_outcome(run).get("retry_at", time.time())
                while time.time() < deadline:
                    self._stop_if_closed(run)
                    if self._retry_cancel_path(run).exists():
                        return previous
                    saved = self._saved_outcome(run)
                    self._write_outcome(
                        run,
                        {
                            **saved,
                            "seconds": time.monotonic() - started,
                            "retry_clock": time.time(),
                        },
                    )
                    time.sleep(min(self.poll_seconds, max(0, deadline - time.time())))
                # Interrupt and delivery share the record lock, so cancellation
                # either prevents delivery or interrupts the delivered attempt.
                with record.record_lock(run):
                    self._stop_if_closed(run)
                    if self._retry_cancel_path(run).exists():
                        return previous
                    if run.read_only and run.expected_head:
                        self._review_admit(run)
                        self._check_foreign(run, driver, "send")
                        try:
                            worktrees.verify_detached(run, run.expected_head)
                        except (OSError, UnicodeError) as error:
                            return TurnOutcome(
                                engines.FAILED,
                                reason=f"cannot retry the review: {error}",
                            )
                    try:
                        text = (run.folder / f"turn-{run.turn}.prompt.md").read_text(
                            encoding="utf-8"
                        )
                    except OSError:
                        return TurnOutcome(
                            engines.FAILED,
                            reason="capacity resend stopped: missing original prompt",
                            provider_error=True,
                            provider_kind="capacity",
                        )
                    self._save_screen_baseline(run, run.turn)
                    attempt["sending"] = True
                    delivery_started = time.monotonic()
                    saved = self._saved_outcome(run)
                    self._write_outcome(
                        run, {**saved, "attempts": attempts, "retry_clock": None}
                    )
                    try:
                        with self._engine_calls(run):
                            driver.send(run, text)
                    except RunError:
                        return TurnOutcome(
                            engines.FAILED,
                            reason="capacity retry delivery is uncertain; ask the lead",
                            provider_error=True,
                            provider_kind="capacity",
                        )
                    attempt["seconds"] += time.monotonic() - delivery_started
                    attempt["sent"] = True
                    attempt["sending"] = False
                    self._write_outcome(
                        run,
                        {
                            **saved,
                            "attempts": attempts,
                            "retry_at": None,
                            "retry_clock": None,
                        },
                    )
            attempt_started = time.monotonic() - attempt["seconds"]
            try:
                outcome = self._wait_turn(run, driver)
            finally:
                attempt["seconds"] = time.monotonic() - attempt_started
                saved = self._saved_outcome(run)
                # A provider wait saved for the open attempt stays with it.
                attempt["provider_kind"] = (saved.get("waiting") or {}).get("kind")
                self._write_outcome(run, {**saved, "attempts": attempts})
            attempt.update(
                result=outcome.state,
                provider_kind=outcome.provider_kind
                or ("outage" if outcome.provider_error else None),
            )
            self._save_outcome(run, outcome, time.monotonic() - started)
            saved = self._saved_outcome(run)
            self._write_outcome(run, {**saved, "attempts": attempts})
            if (
                not outcome.provider_error
                or outcome.provider_kind != "capacity"
                or len(attempts) > run.capacity_retries
                or self._retry_cancel_path(run).exists()
            ):
                return outcome
            if not (run.folder / f"turn-{run.turn}.prompt.md").is_file():
                return outcome
            attempts.append(self._attempt(False))
            journaled = self._saved_outcome(run)
            journaled.pop("waiting", None)
            self._write_outcome(
                run,
                {
                    **journaled,
                    "attempts": attempts,
                    "retry_at": time.time() + run.capacity_wait,
                    "retry_clock": time.time(),
                    "seconds": time.monotonic() - started,
                },
            )
            self._warn(
                f"WARNING: {run.engine} {run.model} at capacity; "
                f"retry {len(attempts) - 1} of {run.capacity_retries} "
                f"in {run.capacity_wait}s"
            )

    def _finish(
        self,
        run: Run,
        driver: Driver,
        outcome: TurnOutcome,
        started: float,
        window: str | None,
    ) -> int:
        """Collect and commit an ended turn; Ctrl-C leaves it to `--recover`."""
        try:
            return self._complete(run, driver, outcome, started, window)
        except KeyboardInterrupt as error:
            message = (
                f"interrupted while collecting turn {run.turn} of {run.id}; "
                "its saved state is kept"
            )
            self._record_exit(run, exits.INTERRUPTED, message, last_variant="complete")
            raise RunError(
                exits.INTERRUPTED, message, "complete", run=run.id
            ) from error

    def _stop_if_closed(self, run: Run) -> None:
        """Stop with 72 when the stored record is closed."""
        try:
            stored = record.load(run.id, self.env)
        except record.RecordError:
            return
        if stored.status == record.CLOSED:
            raise RunError(exits.SESSION_GONE, f"{run.id} was closed", run=run.id)

    def _observe(self, run: Run, driver: Driver) -> TurnOutcome:
        try:
            with self._engine_calls(run):
                return driver.wait(run)
        except RunError as error:
            self._stop_if_closed(run)
            self._record_exit(
                run,
                error.code,
                str(error),
                last_variant=error.variant,
                status=record.FAILED,
            )
            raise

    def _wait_turn(self, run: Run, driver: Driver) -> TurnOutcome:
        """Wait for the current turn to end, by itself or by a provider wait.

        A `capacity` wait that the driver reads from the screen ends the turn
        at once; any other wait ends it once it has lasted the stall time.
        The core interrupts the turn and returns it as a provider failure.
        """
        last_screen: str | None = None
        last_stable: str | None = None
        last_change = time.monotonic()
        checkpoint = time.monotonic()
        waiting: engines.ProviderWait | None = None
        wait_started = wait_since = 0.0
        # An earlier command can have saved a wait and stopped. A wait it
        # interrupted the turn for still ends this turn when the turn ends
        # within the time an interrupt is given. Any other saved wait is
        # cleared unless the screen still shows it.
        leftover = self._saved_outcome(run).get("waiting")
        ended: engines.ProviderWait | None = None
        end_deadline = 0.0
        earlier_interrupt = bool(leftover and leftover.get("interrupted"))
        if leftover and earlier_interrupt:
            ended = engines.ProviderWait(leftover["kind"], leftover["message"])
            end_deadline = time.monotonic() + WAIT_END_SECONDS
        while True:
            now = time.monotonic()
            elapsed, checkpoint = now - checkpoint, now
            saved = self._saved_outcome(run)
            if saved.get("attempts"):
                saved["attempts"][-1]["seconds"] += elapsed
                saved["seconds"] = (saved.get("seconds") or 0.0) + elapsed
                self._write_outcome(run, saved)
            outcome = self._observe(run, driver)
            if outcome.state != engines.RUNNING:
                return self._wait_outcome(run, outcome, ended)
            stored = self._load(run.id)
            if stored.status == record.CLOSED:
                raise RunError(exits.SESSION_GONE, f"{run.id} was closed", run=run.id)
            state = self._session_state(run.id)
            if state != LIVE:
                self._stop_if_closed(run)
                outcome = self._observe(run, driver)
                if outcome.state != engines.RUNNING:
                    return self._wait_outcome(run, outcome, ended)
                if state == DEAD:
                    # A failed turn: its edits are collected and committed.
                    message, outage = self._exit_reason(
                        run,
                        driver,
                        f"the engine of {run.id} exited before the turn ended",
                    )
                    self._record_exit(
                        run,
                        exits.PROVIDER_ERROR if outage else exits.ENGINE_FAILED,
                        message,
                        status=record.FAILED,
                        ended_at=time.time(),
                    )
                    return outage or TurnOutcome(engines.FAILED, reason=message)
                message = f"the session of {run.id} is gone"
                self._record_exit(
                    run,
                    exits.SESSION_GONE,
                    message,
                    status=record.FAILED,
                    ended_at=time.time(),
                )
                raise RunError(exits.SESSION_GONE, message, run=run.id)
            last_screen = self._screen_text(run.id, last_screen)
            stable = self._stable_screen(driver, last_screen)
            wait = None if last_screen is None else driver.provider_wait(last_screen)
            if ended is not None and earlier_interrupt:
                if time.monotonic() >= end_deadline:
                    # The earlier interrupt did not end the turn; a wait
                    # the screen still shows is taken up as a new one.
                    ended, earlier_interrupt = None, False
            elif ended is not None:
                if time.monotonic() >= end_deadline:
                    message = (
                        f"turn {run.turn} of {run.id} did not end when interrupted "
                        "during a provider wait; the session is left running"
                    )
                    self._record_exit(run, exits.STALLED, message)
                    raise RunError(exits.STALLED, message, run=run.id)
            elif wait is None:
                if waiting is not None or leftover:
                    waiting = leftover = None
                    self._note_wait(run, None, 0.0)
            else:
                leftover = None
                if waiting is None:
                    wait_started, wait_since = time.monotonic(), time.time()
                if wait != waiting:
                    waiting = wait
                    self._note_wait(run, wait, wait_since)
                if (
                    wait.kind == "capacity"
                    or time.monotonic() - wait_started >= self.stall_seconds
                ):
                    self._note_wait(run, wait, wait_since, interrupted=True)
                    try:
                        # Interrupt and delivery share the record lock.
                        with record.record_lock(run), self._engine_calls(run):
                            driver.interrupt(run)
                    except RunError:
                        if self._session_state(run.id) == LIVE:
                            raise
                        # The session ended; the next pass records how.
                        continue
                    ended, earlier_interrupt = wait, False
                    end_deadline = time.monotonic() + WAIT_END_SECONDS
            if stable != last_stable:
                last_stable, last_change = stable, time.monotonic()
                run = self._update(run, last_screen_change_at=time.time())
            elif ended is None and (
                time.monotonic() - last_change >= self.stall_seconds
            ):
                minutes = f"{self.stall_seconds / 60:g}"
                message = (
                    f"the screen of {run.id} did not change for {minutes} min; "
                    "the session is left running"
                )
                self._record_exit(run, exits.STALLED, message)
                raise RunError(exits.STALLED, message, run=run.id)
            time.sleep(self.poll_seconds)

    def _hold(self, run: Run, kind: str) -> None:
        """Record a run's provider failure as a hold of the owner's set length."""
        with contextlib.suppress(Exception):
            answers = choices.read(None, env=self.env)["answers"]
            hold = holds.start(
                run.engine,
                run.model,
                kind,
                holds.minutes(answers),
                run=run.id,
                env=self.env,
            )
            if hold is not None:
                until = time.strftime("%H:%M", time.localtime(hold.until))
                self._warn(f"WARNING: {hold.name()} is held after {kind} until {until}")

    def _wait_outcome(
        self, run: Run, outcome: TurnOutcome, ended: engines.ProviderWait | None
    ) -> TurnOutcome:
        """Return an ended turn's outcome, failed when a provider wait ended it.

        A turn that failed by itself, or that replied before the interrupt
        reached it, keeps its own outcome.
        """
        if ended is None or outcome.state == engines.FAILED or outcome.reply:
            return outcome
        return TurnOutcome(
            engines.FAILED,
            reason=f"{run.engine} waited for the provider: {ended.message}",
            provider_error=True,
            provider_kind=ended.kind,
        )

    def _note_wait(
        self,
        run: Run,
        wait: engines.ProviderWait | None,
        since: float,
        *,
        interrupted: bool = False,
    ) -> None:
        """Save the open turn's provider wait, or its end, and warn of a new one.

        `interrupted` marks a saved wait that the core is about to interrupt
        the turn for, so a later command still ends the turn by it.
        """
        saved = self._saved_outcome(run)
        if saved:
            attempts = saved.get("attempts")
            if attempts:
                attempts[-1]["provider_kind"] = None if wait is None else wait.kind
            saved.pop("waiting", None)
            if wait is not None:
                saved["waiting"] = {
                    "kind": wait.kind,
                    "message": wait.message,
                    "since": since,
                    **({"interrupted": True} if interrupted else {}),
                }
            self._write_outcome(run, saved)
        if wait is not None and not interrupted:
            self._warn(
                f"WARNING: {run.engine} {run.model} waits for the provider "
                f"({wait.kind}): {wait.message}"
            )

    def _complete(
        self,
        run: Run,
        driver: Driver,
        outcome: TurnOutcome,
        started: float,
        window: str | None,
    ) -> int:
        """Collect an ended turn, commit it and print its summary."""
        reply = outcome.reply if outcome.state == engines.DONE else None
        if (
            run.turn_state == record.SENT
            or self._saved_outcome(run).get("state") is None
        ):
            self._save_outcome(run, outcome, time.monotonic() - started)
        if run.turn_state == record.SENT:
            reply_path = None
            if reply:
                path = run.folder / f"turn-{run.turn}.md"
                record.write_once(path, reply)
                reply_path = str(path)
            run = self._update(
                run,
                turn_state=record.COLLECTED,
                reply=reply_path,
                status=record.FAILED
                if outcome.state == engines.FAILED
                else record.WAITING,
            )
        code, message, variant = _outcome_exit(outcome), None, None
        context: dict[str, object] = {"run": run.id, "worktree": run.worktree}
        if outcome.state == engines.FAILED:
            message = outcome.reason or "the turn failed"
            if outcome.provider_error:
                variant = outcome.provider_kind or "outage"
                attempts = self._saved_outcome(run).get("attempts", [])
                if attempts and attempts[-1]["sending"] and not attempts[-1]["sent"]:
                    variant = "uncertain"
                else:
                    self._hold(run, variant)
                    if variant == "outage" and self._session_state(run.id) == DEAD:
                        variant = "ended"
            if outcome.signed_out and not outcome.provider_error:
                fix = self._signed_out_fix(run.engine)
                if fix:
                    variant = "fix"
                context.update(engine=run.engine, fix=fix)
        elif not reply:
            message = f"turn {run.turn} of {run.id} ended with no reply"
        commit, files = None, 0
        if run.read_only:
            changed = self._changed(run)
            for name in changed:
                self._warn(
                    f"WARNING: read-only run {run.id} changed "
                    f"{Path(run.worktree) / name}"
                )
            if changed and not message:
                message = "changed " + ", ".join(
                    str(Path(run.worktree) / name) for name in changed
                )
        else:
            run, commit, files, commit_code, commit_message, commit_variant = (
                self._commit(run)
            )
            if commit_code and code:
                self._warn(f"emb run: also exit {commit_code}: {commit_message}")
            elif commit_code:
                code, message = commit_code, commit_message
                variant = commit_variant
        run = self._record_exit(
            run,
            code,
            message,
            last_variant=variant,
            owner_wait=(),
            owner_read=(),
            owner_denied=(),
            answered_at=None,
        )
        saved = self._saved_outcome(run)
        saved.pop("waiting", None)
        seconds = time.monotonic() - started
        self._write_outcome(
            run,
            {
                **saved,
                "exit": code,
                "seconds": seconds,
                **({"retry_clock": None} if "retry_clock" in saved else {}),
            },
        )
        if code == exits.PROVIDER_ERROR:
            # The saved variant stays the failure's own; the lines name the
            # fallback start while the owner's list has one that applies.
            shown, fallback = steps.shown_variant(run)
            if fallback is not None:
                variant = shown
                context["fallback"] = fallback
        elif code == exits.OK:
            with contextlib.suppress(OSError):
                holds.succeeded(run.engine, run.model, env=self.env)
        text = exits.line(code, variant, **context)
        if text and text.startswith("owner:"):
            run = self._wait_owner(run, text)
        self._warn_denial_owners(run, code)
        self._print_turn(run, code, files, commit, reply, seconds, window)
        if code:
            raise RunError(code, message or "", variant, **context)
        return exits.OK

    def _signed_out_fix(self, engine: str) -> str | None:
        try:
            item = status.read(self.env, refresh=True)[engine]
        except Exception:  # noqa: BLE001
            return None
        return next(
            (req.fix for req in item.requirements if not req.met and req.fix), None
        )

    def _own_commit(self, run: Run, head: str) -> bool:
        """Return whether HEAD is this turn's commit, made but not recorded."""
        if head in run.commits or run.expected_head is None:
            return False
        parent = self._git_out(run.worktree, "rev-parse", "-q", "--verify", f"{head}^")
        subject = self._git_out(run.worktree, "log", "-1", "--format=%s", head)
        return parent == run.expected_head and subject == self._subject(run)

    def _write_outcome(self, run: Run, data: Mapping[str, Any]) -> None:
        record.write_private(
            record.outcome_path(run, run.turn), json.dumps({"denied_paths": [], **data})
        )

    def _save_outcome(self, run: Run, outcome: TurnOutcome, seconds: float) -> None:
        """Save how the current turn ended, for its commit and `--recover`."""
        saved = self._saved_outcome(run)
        denials = list(saved.get("denied_paths", []))
        if run.sandbox != sandbox.NONE and run.sandbox_paths:
            output = [outcome.reply or "", outcome.reason or ""]
            driver = self._optional_driver(run.engine)
            with contextlib.suppress(
                engines.DriverError, tmux.TmuxError, OSError, paths.RuntimeDirError
            ):
                output.append(driver.turn_output(run))
            with contextlib.suppress(
                engines.DriverError, tmux.TmuxError, OSError, paths.RuntimeDirError
            ):
                output.append(self._attempt_screen(run, driver))
            quoted = sandbox.supplied_diagnostics(self._supplied_texts(run))
            detected = [
                item
                for text in output
                for item in sandbox.denied_paths(text, run.sandbox_paths, quoted)
            ]
            identities = {
                item["path"]: item["resolved"]
                for item in run.sandbox_paths.get("hidden", [])
            }
            current: dict[str, dict[str, Any]] = {}
            for item in detected:
                target = identities.get(item["path"], item["path"])
                previous = current.get(target)
                current[target] = (
                    item if previous is None else sandbox.merge_denial(previous, item)
                )
            for target, item in current.items():
                previous = next(
                    (
                        old
                        for old in denials
                        if identities.get(old["path"], old["path"]) == target
                    ),
                    None,
                )
                if previous is not None:
                    previous.update(sandbox.merge_denial(previous, item))
                    continue
                denials.append(item)
                self._warn(
                    f"WARNING: {run.id} was denied {item['path']} ({item['reason']})"
                )
        data = {
            **saved,
            "denied_paths": denials,
            "state": outcome.state,
            "reason": outcome.reason,
            "provider_error": outcome.provider_error,
            "provider_kind": outcome.provider_kind
            or ("outage" if outcome.provider_error else None),
            "signed_out": outcome.signed_out,
            "incomplete": incomplete_reason(outcome),
            "seconds": seconds,
        }
        if not (saved.get("waiting") or {}).get("interrupted"):
            # A wait the turn was interrupted for stays until the retry is
            # journaled or the turn is completed, so recovery ends the
            # turn the same way.
            data.pop("waiting", None)
        self._write_outcome(run, data)

    def _supplied_texts(self, run: Run) -> Iterator[str]:
        """Yield text Ember gave the worker, so quoted diagnostics are not denials.

        The brief, every turn message, the files under the run's own read
        paths and the lines of tracked worktree files that match
        `sandbox.DENIAL_PATTERN`. Each read path is resolved, then walked
        without following symlinks inside it, up to `SUPPLIED_FILES` files
        of at most `SUPPLIED_BYTES` bytes each; unreadable or binary files
        are skipped.
        """
        for path in (
            run.folder / record.BRIEF_NAME,
            *sorted(run.folder.glob("turn-*.prompt.md")),
        ):
            with contextlib.suppress(OSError, UnicodeError):
                yield path.read_text(encoding="utf-8")
        files = 0
        for root in run.read:
            for path in _walk_files(Path(root).resolve()):
                if files >= SUPPLIED_FILES:
                    break
                files += 1
                with contextlib.suppress(OSError, UnicodeError):
                    if path.stat().st_size <= SUPPLIED_BYTES:
                        yield path.read_text(encoding="utf-8")
        if run.worktree and Path(run.worktree).is_dir():
            with contextlib.suppress(RunError):
                result = self._git(
                    run.worktree,
                    "grep",
                    "-I",
                    "-h",
                    "-i",
                    "-E",
                    "-e",
                    sandbox.DENIAL_PATTERN,
                )
                if result.returncode == 0:
                    yield result.stdout

    def _hidden_notices(self) -> list[Path]:
        """Return the resolved folders in Settings, Hidden notices."""
        with contextlib.suppress(db.DatabaseError):
            values = choices.read(env=self.env)["answers"]["sandbox.hidden_notices"]
            return [Path(path).resolve() for path in values["value"]]
        return []

    def _warn_denial_owners(self, run: Run, code: int) -> None:
        """Print denied-path owner actions after the turn's exit is recorded.

        A denial of a path inside a folder in Settings, Hidden notices has no
        owner action: the owner has already decided that folder.
        """
        hidden = self._hidden_notices()
        for item in self._saved_outcome(run).get("denied_paths", []):
            if item["reason"] == "startup file":
                continue
            target = Path(item["path"]).resolve()
            if any(target.is_relative_to(folder) for folder in hidden):
                continue
            text = None
            read = None
            problem = sandbox.read_path_problem(item["path"], self.env)
            if problem:
                text = (
                    f"owner: {problem}; it cannot be added to "
                    "Settings, Sandbox read paths"
                )
            elif item["reason"] == "hidden" and item["allow_path"] is None:
                text = (
                    f"owner: {item['path']} is hidden; no folder can be offered "
                    "because each folder that holds it also holds private files"
                )
            elif item["reason"] != "protected":
                reads = [p for p in run.read_effective if p not in run.read]
                with contextlib.suppress(db.DatabaseError):
                    reads = list(
                        choices.read(env=self.env)["answers"]["sandbox.read"]["value"]
                    )
                reads = list(
                    dict.fromkeys([*reads, item["allow_path"] or item["path"]])
                )
                read = item["allow_path"] or item["path"]
                setting = shlex.quote("sandbox.read=" + json.dumps(reads))
                qualification = (
                    "the turn finished (exit 0); read access is needed only if "
                    "the worker's report says the work needed the path; "
                    if code == exits.OK
                    else ""
                )
                text = (
                    f"owner: {qualification}Settings, Sandbox read paths; "
                    f"emb choices --set {setting}"
                )
            if text is not None:
                if item["reason"] == "secret location":
                    text = (
                        f"owner: Overview offers no Allow reading for {item['path']}; "
                        + ("" if problem else "it can hold credentials; ")
                        + "folders inside $XDG_CONFIG_HOME are never offered; "
                        + text.removeprefix("owner: ")
                    )
                self._warn(text)
                run = self._wait_owner(run, text, read, str(target))

    def _wait_owner(
        self,
        run: Run,
        text: str,
        read: str | None = None,
        denied: str | None = None,
    ) -> Run:
        """Store a printed owner action for an unparented run."""
        if run.parent is not None:
            return run
        current = record.load(run.id, self.env)
        if text in current.owner_wait:
            return current
        return record.update(
            current,
            {
                "owner_wait": (*current.owner_wait, text),
                "owner_read": (*current.owner_read, read or ""),
                "owner_denied": (*current.owner_denied, denied or ""),
                "answered_at": None,
            },
            allow_closed=True,
        )

    def _owner_state(self, run: Run) -> Run:
        """End a denial wait once the owner has decided every denied path.

        A denial's owner line is decided when its suggested read value is in
        `sandbox.read`, or when its resolved denied path lies inside a folder
        in Settings, Hidden notices. An owner line without a denied path or a
        suggested value, such as a failure, needs `--answered`.
        """
        if run.parent is not None or not run.owner_wait:
            return run
        count = len(run.owner_wait)
        if len(run.owner_read) != count:
            return run
        denied = run.owner_denied if len(run.owner_denied) == count else ("",) * count
        try:
            answers = choices.read(env=self.env)["answers"]
        except db.DatabaseError:
            return run
        reads = answers["sandbox.read"]["value"]
        hidden = [
            Path(path).resolve() for path in answers["sandbox.hidden_notices"]["value"]
        ]

        def decided(read: str, path: str) -> bool:
            """Return whether the owner allowed the offer or hid the denied path."""
            if path and any(Path(path).resolve().is_relative_to(f) for f in hidden):
                return True
            return bool(read) and read in reads

        if all(decided(*pair) for pair in zip(run.owner_read, denied, strict=True)):
            return record.update(
                run,
                {"owner_wait": (), "owner_read": (), "owner_denied": ()},
                allow_closed=True,
            )
        return run

    def answered(self, run_id: str) -> int:
        """Record the owner's reply and end this run's pending owner wait."""
        run = self._load(run_id)
        if run.parent is None and run.owner_wait:
            record.update(
                run,
                {
                    "owner_wait": (),
                    "owner_read": (),
                    "owner_denied": (),
                    "answered_at": time.time(),
                },
                allow_closed=True,
            )
        return exits.OK

    def _saved_outcome(self, run: Run) -> dict[str, Any]:
        try:
            return record.load_outcome(run, run.turn)
        except record.RecordError as error:
            if isinstance(error.__cause__, FileNotFoundError):
                return {}
            raise RunError(exits.ENGINE_FAILED, str(error), run=run.id) from error

    def _subject(self, run: Run) -> str:
        """Return the commit subject of the current turn."""
        incomplete = self._saved_outcome(run).get("incomplete")
        if incomplete not in INCOMPLETE_REASONS:
            incomplete = None
        return commit_subject(run.subject, run.turn, incomplete)

    def _files(self, run: Run, commit: str) -> int:
        names = self._git_out(run.worktree, "diff", "--name-only", f"{commit}^", commit)
        return len(names.splitlines()) if names else 0

    def _retry_commit(
        self, run: Run
    ) -> tuple[Run, str | None, int, int, str | None, str | None]:
        """Complete an earlier turn's result before sending another message."""
        with self._collection(run, time.monotonic()) as started:
            outcome = self._recovered_outcome(run, self._read_reply(run))
            if self._saved_outcome(run).get("state") is None:
                self._save_outcome(run, outcome, time.monotonic() - started)
            result = (
                (run, None, 0, exits.OK, None, None)
                if run.read_only
                else self._commit(run)
            )
            saved = self._saved_outcome(run)
            self._write_outcome(
                run,
                {
                    **saved,
                    "exit": _outcome_exit(outcome) or result[3],
                    "seconds": time.monotonic() - started,
                },
            )
            self._warn_denial_owners(run, _outcome_exit(outcome) or result[3])
            return result

    def _commit(
        self, run: Run
    ) -> tuple[Run, str | None, int, int, str | None, str | None]:
        """Commit the turn's changes in the run's worktree.

        Returns:
            The run, the commit or `None`, the number of files, the exit code
            and its message and exit-line variant.
        """
        if run.turn_state == record.COMMITTED:
            return run, None, 0, exits.OK, None, None
        worktree = run.worktree
        branch = self._git_out(worktree, "symbolic-ref", "-q", "--short", "HEAD")
        head = self._git_out(worktree, "rev-parse", "-q", "--verify", "HEAD")
        if branch != run.branch or head != run.expected_head:
            if branch == run.branch and head and self._own_commit(run, head):
                run = self._update(
                    run,
                    commits=(*run.commits, head),
                    expected_head=head,
                    turn_state=record.COMMITTED,
                )
                (run.folder / HOOK_REFUSAL_NAME).unlink(missing_ok=True)
                return run, head, self._files(run, head), exits.OK, None, None
            message = (
                f"the branch or HEAD moved in {worktree}: {branch or 'detached'} at "
                f"{head}, expected {run.branch} at {run.expected_head}; "
                "nothing committed"
            )
            return run, None, 0, exits.MOVED, message, None
        added = self._git(worktree, "add", "-A")
        if added.returncode:
            message = f"git add failed in {worktree}: {_first_line(added.stderr)}"
            return run, None, 0, exits.HOOK_REFUSED, message, "add"
        staged = self._git(worktree, "diff", "--cached", "--name-only", "-z")
        names = [name for name in staged.stdout.split("\0") if name]
        if not names:
            run = self._update(run, turn_state=record.COMMITTED)
            (run.folder / HOOK_REFUSAL_NAME).unlink(missing_ok=True)
            return run, None, 0, exits.OK, None, None
        args = ["commit", "-q", "-m", self._subject(run)]
        if run.trailers:
            args += ["-m", "\n".join(run.trailers)]
        result = self._git(worktree, *args)
        if result.returncode:
            record.write_private(
                run.folder / HOOK_REFUSAL_NAME, result.stdout + result.stderr
            )
            reason = _first_line(result.stderr or result.stdout) or "no reason given"
            message = f"git commit was refused in {worktree}: {reason}"
            return run, None, 0, exits.HOOK_REFUSED, message, None
        commit = self._git_out(worktree, "rev-parse", "HEAD")
        if commit is None:
            raise RunError(exits.UNEXPECTED, f"cannot read HEAD in {worktree}")
        run = self._update(
            run,
            commits=(*run.commits, commit),
            expected_head=commit,
            turn_state=record.COMMITTED,
        )
        (run.folder / HOOK_REFUSAL_NAME).unlink(missing_ok=True)
        return run, commit, len(names), exits.OK, None, None

    def _hook_message(self, run: Run, text: str) -> str:
        """Prepend the saved refusal, capped by lines and UTF-8 bytes."""
        try:
            output = (run.folder / HOOK_REFUSAL_NAME).read_text(encoding="utf-8")
        except FileNotFoundError:
            return text
        tail = "".join(output.splitlines(keepends=True)[-HOOK_OUTPUT_LINES:])
        tail = tail.encode("utf-8")[-HOOK_OUTPUT_BYTES:].decode(
            "utf-8", errors="ignore"
        )
        note = (
            "\n[Hook output cut to its last 200 lines and 64 KiB.]"
            if tail != output
            else ""
        )
        fence = "```"
        while fence in tail:
            fence += "`"
        end = "" if tail.endswith("\n") else "\n"
        return (
            "The commit hook refused your last turn's commit:\n\n"
            f"{fence}\n{tail}{end}{fence}{note}\n\n{text}"
        )

    def _print_turn(
        self,
        run: Run,
        code: int,
        files: int,
        commit: str | None,
        reply: str | None,
        seconds: float,
        window: str | None,
    ) -> None:
        effort = run.effort or "default"
        speed = f" · {run.speed}" if run.speed else ""
        self._say(
            f"{run.engine} {run.model} · {effort}{speed} · {round(seconds)}s · "
            f"exit {code} · {files} files · turn {run.turn}"
        )
        if self.quiet:
            return
        for name, value in (
            ("run", run.id),
            ("worktree", run.worktree),
            ("branch", run.branch),
            ("commit", commit),
            ("window", window),
            ("reply", run.reply),
        ):
            self._say(f"{name} {value or '-'}")
        if reply is not None:
            self._say(REPLY_MARK)
            self._say(reply.rstrip("\n"))

    # Commands on a run

    def send(
        self,
        run_id: str,
        message_file: str,
        *,
        force: bool = False,
        review: ReviewFollowUp | None = None,
    ) -> int:
        """Send a message into a run's session and wait for its turn.

        Args:
            run_id: The run.
            message_file: The file holding the message.
            force: Send even when the session holds messages Ember did not
                send; every other check still applies.
            review: The saved heads and turn of a follow-up flow review.

        Returns:
            The exit code.

        Raises:
            RunError: The message cannot be sent, or the turn did not end
                with exit 0.
            ReviewUnavailableError: A follow-up can start in a new session.
        """
        try:
            text = Path(message_file).read_text(encoding="utf-8")
        except FileNotFoundError as error:
            raise RunError(exits.NO_INPUT, f"{message_file} does not exist") from error
        except (OSError, UnicodeDecodeError) as error:
            raise RunError(
                exits.NO_INPUT, f"cannot read {message_file}: {error}"
            ) from error
        if not text.strip():
            raise RunError(exits.USAGE, f"the message {message_file} is empty")
        self._load(run_id)
        with self._turn_lock(run_id):
            run = self._load(run_id)
            if review is not None and self._review_already_sent(run, review, text):
                if run.status == record.CLOSED:
                    return exits.OK  # The flow reads the saved collected reply.
                return self._recover(run)
            if run.status == record.CLOSED:
                if review is not None:
                    raise ReviewUnavailableError(f"{run_id} is closed")
                raise RunError(
                    exits.SESSION_GONE, f"{run_id} is closed", "send", run=run_id
                )
            if review is not None:
                with self._engine_calls(run, "send"):
                    if not tmux.exists(run_id, env=self.env) or tmux.pane_dead(
                        run_id, env=self.env
                    ):
                        raise ReviewUnavailableError(
                            f"the session of {run_id} has ended"
                        )
            elif self._session_state(run_id) != LIVE:
                raise RunError(
                    exits.SESSION_GONE,
                    f"the session of {run_id} has ended",
                    "send",
                    run=run_id,
                )
            driver = self._driver(run.engine)
            if run.turn_state == record.SENT:
                raise RunError(
                    exits.REFUSED,
                    f"turn {run.turn} of {run_id} has not been collected",
                    "busy",
                    run=run_id,
                )
            if force and review is None:
                with contextlib.suppress(engines.DriverError, tmux.TmuxError):
                    driver.accept_input(run)
            else:
                self._check_foreign(run, driver, "send")
            if self._needs_collection(run):
                run, _, _, code, message, variant = self._retry_commit(run)
                if code and not (code == exits.HOOK_REFUSED and variant != "add"):
                    self._record_exit(run, code, message, last_variant=variant)
                    raise RunError(
                        code, message or "", variant, run=run_id, worktree=run.worktree
                    )
                if code == exits.HOOK_REFUSED:
                    text = self._hook_message(run, text)
            with self._engine_calls(run):
                idle = driver.idle_state(run)
            if idle.state != engines.IDLE:
                raise RunError(
                    exits.REFUSED,
                    f"{run_id} is {idle.state}: {idle.reason}",
                    "busy",
                    run=run_id,
                )
            if review is not None:
                run = self._advance_review(run, review)
            started = time.monotonic()
            turn = run.turn + 1
            if run.read_only:
                self._save_snapshot(run, turn)
            if review is not None:
                self._review_admit(run)
            previous = {
                "status": run.status,
                "turn": run.turn,
                "turn_state": run.turn_state,
                "reply": run.reply,
                "expected_head": run.expected_head,
                "owner_wait": run.owner_wait,
                "owner_read": run.owner_read,
                "owner_denied": run.owner_denied,
                "answered_at": run.answered_at,
            }
            run = self._turn_sent(run, turn, text)
            try:
                with self._engine_calls(run, "send"):
                    driver.send(run, text)
            except RunError as error:
                if review is not None:
                    error.variant = "uncertain"
                # An uncertain prompt keeps the new turn pending for recovery.
                changes = (
                    {}
                    if review is not None
                    or isinstance(error.__cause__, DeliveryUncertainError)
                    else previous
                )
                self._record_exit(
                    run,
                    error.code,
                    str(error),
                    last_variant=error.variant,
                    **changes,
                )
                error.context.setdefault("run", run_id)
                raise
            except KeyboardInterrupt as error:
                message = f"interrupted while sending to {run_id}"
                variant = "uncertain" if review is not None else "send"
                self._record_exit(
                    run,
                    exits.INTERRUPTED,
                    message,
                    last_variant=variant,
                    **({} if review is not None else previous),
                )
                raise RunError(
                    exits.INTERRUPTED, message, variant, run=run_id
                ) from error
            (run.folder / HOOK_REFUSAL_NAME).unlink(missing_ok=True)
            return self._turn(run, driver, started, None)

    def _review_already_sent(self, run: Run, review: ReviewFollowUp, text: str) -> bool:
        """Identify the exact pending turn, or require a settled previous turn."""
        parent = run.parent or {}
        if (
            not run.read_only
            or not run.detached
            or parent.get("command") != "flow"
            or parent.get("id") != review.flow
        ):
            raise RunError(
                exits.REFUSED,
                f"cannot verify {run.id} as this flow's reviewer",
                run=run.id,
            )
        if run.owner_wait or run.last_variant == "uncertain":
            raise RunError(
                exits.REFUSED,
                f"{run.id} needs the lead before continuing the review",
                run=run.id,
            )
        if run.turn == review.previous_turn and run.turn_state == record.COLLECTED:
            if run.last_exit not in (None, exits.OK):
                raise RunError(
                    exits.REFUSED, f"the last turn of {run.id} failed", run=run.id
                )
            return False
        if (
            run.turn == review.previous_turn + 1
            and run.expected_head == review.head
            and (run.status != record.CLOSED or run.turn_state == record.COLLECTED)
        ):
            prompt = run.folder / f"turn-{run.turn}.prompt.md"
            with contextlib.suppress(OSError, UnicodeError):
                if prompt.read_text(encoding="utf-8") == text:
                    return True
        raise RunError(
            exits.REFUSED,
            f"cannot reconcile review turn {review.previous_turn + 1} of {run.id}",
            run=run.id,
        )

    def _review_admit(self, run: Run) -> None:
        """Check flow admission immediately before advancing or delivering."""
        if self.prepare_stop is not None and self.prepare_stop.is_set():
            raise RunError(exits.INTERRUPTED, "the runner is stopping", run=run.id)
        if self.admit is not None:
            self.admit(run)

    def _advance_review(self, run: Run, review: ReviewFollowUp) -> Run:
        """Verify and advance the detached worktree while holding the turn lock."""
        self._review_admit(run)
        with self._worktree_lock(Path(run.common or run.repo)):
            # Preserve ignored files if the runner stops during the advance.
            run = self._update(run, preserve_ignored=True)
            current = run.expected_head or run.base
            if current is None or current not in (review.previous_head, review.head):
                raise ReviewUnavailableError(f"the recorded head of {run.id} changed")
            try:
                worktrees.advance_detached(run, current, review.head)
            except (OSError, UnicodeError) as error:
                raise ReviewUnavailableError(str(error)) from error
            return self._update(run, expected_head=review.head, preserve_ignored=False)

    def recover(self, run_id: str) -> int:
        """Collect a turn that ended while no command waited, or wait for it.

        Args:
            run_id: The run.

        Returns:
            The exit code.

        Raises:
            RunError: The turn did not end with exit 0.
        """
        self._load(run_id)
        with self._turn_lock(run_id):
            run = self._load(run_id)
            return self._recover(run)

    def _recover(self, run: Run) -> int:
        """Collect the current turn while holding the command lock."""
        if run.status == record.CLOSED:
            raise RunError(exits.SESSION_GONE, f"{run.id} is closed", run=run.id)
        started = time.monotonic()
        if run.turn_state == record.SENT:
            driver = self._driver(run.engine)
            self._warn(f"emb run: waiting for turn {run.turn} of {run.id}")
            return self._turn(run, driver, started, None)
        if self._needs_collection(run):
            driver = self._driver(run.engine)
            reply = self._read_reply(run)
            with self._collection(run, started) as started:
                outcome = self._recovered_outcome(run, reply)
                return self._finish(run, driver, outcome, started, None)
        self._warn(
            f"emb run: nothing to recover in {run.id}: "
            f"turn {run.turn} is {run.turn_state or 'not started'}"
        )
        return exits.OK

    def _needs_collection(self, run: Run) -> bool:
        """Return whether commit handling or result completion remains."""
        if run.turn_state == record.COLLECTED and not run.read_only:
            return True
        if run.turn_state not in (record.COLLECTED, record.COMMITTED):
            return False
        saved = self._saved_outcome(run)
        return saved.get("exit") is None and saved.get("seconds") is not None

    def _read_reply(self, run: Run) -> str | None:
        """Read a collected reply, or return None when it is unavailable."""
        if run.reply is not None:
            with contextlib.suppress(OSError, UnicodeError):
                return Path(run.reply).read_text(encoding="utf-8")
        return None

    def _recovered_outcome(self, run: Run, reply: str | None) -> TurnOutcome:
        """Return the outcome of a collected turn, as saved when collected."""
        saved = self._saved_outcome(run)
        state = saved.get("state")
        if state in (engines.DONE, engines.FAILED):
            reason = saved.get("reason")
            return TurnOutcome(
                state,
                reply=reply if state == engines.DONE else None,
                reason=reason if isinstance(reason, str) else None,
                provider_error=saved.get("provider_error") is True,
                provider_kind=saved.get("provider_kind"),
                signed_out=saved.get("signed_out") is True,
            )
        if run.status == record.FAILED:
            return TurnOutcome(engines.FAILED, reason=run.last_reason)
        return TurnOutcome(engines.DONE, reply=reply)

    def screen(self, run_id: str) -> int:
        """Print the text of a run's session.

        Args:
            run_id: The run.

        Returns:
            The exit code.
        """
        run = self._load(run_id)
        if self._session_state(run_id) == MISSING:
            raise RunError(exits.SESSION_GONE, f"{run_id} has no session", run=run_id)
        with self._engine_calls(run):
            text = self._optional_driver(run.engine).screen(run)
        print(
            text, end="" if text.endswith("\n") else "\n", file=self.out or sys.stdout
        )
        return exits.OK

    def interrupt(self, run_id: str) -> int:
        """Interrupt a run's current turn.

        Args:
            run_id: The run.

        Returns:
            The exit code.
        """
        run = self._load(run_id)
        with record.record_lock(run):
            saved = self._saved_outcome(run)
            attempts = saved.get("attempts", [])
            if attempts and not attempts[-1]["sent"] and not attempts[-1]["sending"]:
                record.write_private(self._retry_cancel_path(run), "cancelled")
                self._warn(f"emb run: cancelled capacity resend of {run_id}")
                return exits.OK
            if self._session_state(run_id) != LIVE:
                raise RunError(
                    exits.SESSION_GONE, f"{run_id} has no live session", run=run_id
                )
            if (saved.get("waiting") or {}).get("kind") == "capacity":
                # The waiting command ends this turn for the capacity wait;
                # the lead's interrupt also cancels its resend.
                record.write_private(self._retry_cancel_path(run), "cancelled")
            with self._engine_calls(run):
                self._optional_driver(run.engine).interrupt(run)
        self._warn(f"emb run: interrupted turn {run.turn} of {run_id}")
        return exits.OK

    def attach(self, run_id: str) -> int:
        """Open a new terminal window on a run's session.

        Args:
            run_id: The run.

        Returns:
            The exit code.
        """
        run = self._load(run_id)
        if self._session_state(run_id) == MISSING:
            raise RunError(exits.SESSION_GONE, f"{run_id} has no session", run=run_id)
        terminal = self._settings(None)["answers"]["terminal"]["value"]
        with self._engine_calls(run):
            pid = tmux.open_window(run_id, terminal=terminal, env=self.env)
        self._say(f"window {pid}")
        return exits.OK

    def close(self, run_id: str, *, force: bool = False) -> int:
        """Close a run: end its session and record it closed.

        An unlocked starting run is failed as abandoned before closing.
        A locked starting run is left alone, including with force. Worktrees
        of unstarted preparation runs are removed. Other editing worktrees
        and branches are kept; clean detached worktrees are removed.
        The run's temporary folder is removed even when its worktree stays.

        Args:
            run_id: The run.
            force: Close even while a turn runs, a command waits on it or its
                live session holds messages Ember did not send. A start that
                holds its command lock is still left alone.

        Returns:
            The exit code.

        Raises:
            RunError: A starting run holds its command lock, or a turn is
                running, a command waits on the run or its live session holds
                foreign messages and `force` is false.
        """
        run = self._load(run_id)
        if force and run.status not in (record.CLOSED, record.STARTING):
            self._end_session(run)
            return exits.OK
        with self._turn_lock(run_id, "close"):
            run = self._load(run_id)
            if run.status == record.STARTING:
                with record.record_lock(run):
                    run = abandon_start(record.load(run_id, self.env))
            if force and run.status != record.CLOSED:
                self._end_session(run, command_locked=True)
                return exits.OK
            if run.status == record.CLOSED:
                acknowledged = run.acknowledged_at is not None
                if acknowledged:
                    self._check_close_session(run, session=self._verified_session(run))
                self._end_preparation(run)
                self._finish_close(
                    run, command_locked=True, strict_session=acknowledged
                )
                return exits.OK
            if run.turn_state == record.SENT and (
                run.last_variant == "uncertain" or run.status == record.FAILED
            ):
                attempts = self._saved_outcome(run).get("attempts", [])
                uncertain = (
                    attempts and attempts[-1]["sending"] and not attempts[-1]["sent"]
                )
                # The recorded reason also preserves uncertainty when retry
                # attempt details are unavailable in an older run record.
                if (
                    uncertain
                    or run.last_variant == "uncertain"
                    or run.last_reason
                    == ("capacity retry delivery is uncertain; ask the lead")
                ):
                    raise RunError(
                        exits.REFUSED,
                        f"turn {run.turn} of {run_id} is sent or delivery is uncertain",
                        "close",
                        run=run_id,
                    )
            if run.turn_state == record.COLLECTED and not run.read_only:
                raise RunError(
                    exits.REFUSED,
                    f"turn {run.turn} of {run_id} is collected but not committed",
                    "collected",
                    run=run_id,
                )
            if self._session_state(run_id) == LIVE:
                self._check_close_session(run)
            self._end_session(run, command_locked=True)
        return exits.OK

    def orphan_close_preview(self, run_id: str) -> OrphanClosePreview:
        """Read an orphan's current state without changing it."""
        run = self._load(run_id)
        parent = self._orphan_parent(run)
        session = None
        try:
            session = self._verified_session(run)
            self._check_settled(run)
            self._check_close_session(run, session=session)
        except RunError as error:
            return OrphanClosePreview(run, parent, session, error)
        return OrphanClosePreview(run, parent, session)

    def acknowledge_orphan(self, preview: OrphanClosePreview) -> OrphanCloseReport:
        """Close the confirmed orphan under its parent's and its own locks."""
        if preview.refusal is not None:
            raise preview.refusal
        confirmed = preview.run

        with self._orphan_parent_lock(confirmed) as locked_parent:

            def verify(run: Run) -> None:
                if run.parent == confirmed.parent:
                    if (
                        run.acknowledged_at is not None
                        and run.started_at == confirmed.started_at
                    ):
                        # A previous attempt saved the acknowledgement.
                        return
                    parent = self._orphan_parent(run, locked_parent)
                    if run == confirmed and parent == preview.parent:
                        return
                raise RunError(
                    exits.REFUSED,
                    f"{run.id} or its parent changed since confirmation. "
                    "Open Move to Finished again to review its current state.",
                )

            return self._close_settled(
                confirmed.id,
                precondition=verify,
                expected_session=preview.session,
                acknowledgement=preview.reason,
            )

    def _orphan_parent(
        self, run: Run, locked_parent: str | None = None
    ) -> record.ParentState:
        """Read a run's ownership and explain why a parent still holds it."""
        parent = record.parent_state(run, locked_parent=locked_parent)
        if parent.state == record.PARENT_ORPHANED:
            return parent
        reference = " ".join(part for part in (parent.command, parent.id) if part)
        if parent.state == record.PARENT_UNKNOWN:
            reason = f"Cannot verify parent {reference}. {parent.error}"
        elif wait := record.parent_wait(parent):
            reason = f"Run {run.id} is {wait}."
        elif parent.state == record.PARENT_LIVE:
            reason = f"The parent {reference} still holds {run.id}."
        elif run.status not in record.OPEN:
            reason = f"Run {run.id} is already {run.status}."
        else:
            reason = f"Run {run.id} has no recorded parent."
        if command := record.parent_next(parent):
            reason += f"\n\n{command}"
        raise RunError(exits.REFUSED, reason, run=run.id)

    @contextlib.contextmanager
    def _orphan_parent_lock(self, run: Run) -> Iterator[str | None]:
        """Guard close against a parent starting or resuming."""
        from ember.flows import command as flow_command
        from ember.flows import lock as flow_lock
        from ember.flows import record as flows
        from ember.panels import record as panels

        parent = run.parent or {}
        command, parent_id = parent.get("command"), parent.get("id")
        if parent_id is None:
            yield None
            return
        locked_parent = None
        with contextlib.ExitStack() as stack:
            try:
                if command == "flow" and flows.is_flow_id(parent_id):
                    folder = flows.folder(parent_id, self.env)
                    try:
                        folder.stat()
                    except FileNotFoundError:
                        pass  # A pruned flow has no lifecycle file to lock.
                    else:
                        stack.enter_context(
                            flow_command.lifecycle(parent_id, self.env, blocking=False)
                        )
                        flow = flows.load(parent_id, self.env)
                        if flow_command._starting(flow, self.env):
                            raise RunError(
                                exits.REFUSED,
                                f"The runner for {parent_id} is starting. "
                                "Review the run again after the parent updates.",
                            )
                    stack.enter_context(flow_lock.hold(parent_id, self.env))
                    locked_parent = parent_id
                elif command == "panel" and panels.is_panel_id(parent_id):
                    stack.enter_context(panels.hold(parent_id, self.env))
                    locked_parent = parent_id
            except (flow_lock.Busy, panels.Busy) as error:
                raise RunError(
                    exits.REFUSED,
                    f"The parent {parent_id} is busy. "
                    "Review the run again after the parent updates.",
                ) from error
            except (
                flow_lock.LockError,
                flows.FlowError,
                panels.LockError,
                OSError,
                ValueError,
            ) as error:
                raise RunError(
                    exits.REFUSED, f"Cannot verify parent {parent_id}. {error}"
                ) from error
            yield locked_parent

    def close_settled(
        self,
        run_id: str,
        *,
        precondition: Callable[[Run], None] | None = None,
        terminal_changes: Callable[[Run], Mapping[str, object]] | None = None,
        expected_session: _Session | None = None,
    ) -> int:
        """Close a settled run without force under its command and record locks.

        The callbacks receive the fresh record before any close effects. The
        precondition can refuse on changed ownership or work. Terminal changes
        are saved with the close. If supplied, the session must match the
        one confirmed by the owner. Retrying a closed run can finish cleanup.
        """
        self._close_settled(
            run_id,
            precondition=precondition,
            terminal_changes=terminal_changes,
            expected_session=expected_session,
        )
        return exits.OK

    def _close_settled(
        self,
        run_id: str,
        *,
        precondition: Callable[[Run], None] | None,
        expected_session: _Session | None,
        terminal_changes: Callable[[Run], Mapping[str, object]] | None = None,
        acknowledgement: str | None = None,
    ) -> OrphanCloseReport:
        run = self._load(run_id)
        with self._turn_lock(run_id, "close"):
            with record.record_lock(run):
                run = self._load(run_id)
                self._check_settled(run)
                session = self._verified_session(run)
                if (
                    expected_session is not None
                    and run.status != record.CLOSED
                    and session != expected_session
                ):
                    raise RunError(
                        exits.REFUSED,
                        f"The session of {run_id} changed since confirmation. "
                        "Open Move to Finished again to review its current state.",
                        run=run_id,
                    )
                if precondition is not None:
                    precondition(run)
                self._check_close_session(run, session=session)
                if run.status != record.CLOSED:
                    changes: dict[str, Any] = dict(
                        terminal_changes(run) if terminal_changes is not None else {}
                    )
                    shutdown = self._stop_session(run, session=session)
                    now = time.time()
                    changes.update(
                        status=record.CLOSED,
                        ended_at=run.ended_at if run.ended_at is not None else now,
                        updated_at=now,
                    )
                    if acknowledgement is not None:
                        changes.update(
                            acknowledgement_reason=acknowledgement,
                            acknowledged_at=now,
                            shutdown_warnings=shutdown,
                        )
                    run = replace(run, **changes)
                    record.save(run)
            cleanup = self._finish_close(run, command_locked=True, strict_session=True)
        return OrphanCloseReport(run.shutdown_warnings, cleanup)

    def _check_settled(self, run: Run) -> None:
        """Refuse an unstarted run, unfinished collection or an owner wait."""
        if run.owner_wait:
            raise RunError(
                exits.REFUSED,
                f"{run.id} is waiting for an owner decision",
                run=run.id,
            )
        if (
            run.last_variant == "uncertain"
            or run.last_reason == "capacity retry delivery is uncertain; ask the lead"
        ):
            raise RunError(
                exits.REFUSED,
                f"delivery of turn {run.turn} of {run.id} is uncertain",
                "uncertain",
                run=run.id,
            )
        settled = record.COLLECTED if run.read_only else record.COMMITTED
        if (
            run.status not in (record.WAITING, record.FAILED, record.CLOSED)
            or run.turn <= 0
            or run.turn_state != settled
            or (run.preparation is not None and run.preparation["state"] != "ok")
        ):
            raise RunError(
                exits.REFUSED,
                f"turn {run.turn} of {run.id} is not settled "
                f"({run.status}, {run.turn_state or 'unstarted'})",
                "collected"
                if run.turn_state == record.COLLECTED and not run.read_only
                else None,
                run=run.id,
            )
        if self._needs_collection(run):
            raise RunError(
                exits.REFUSED,
                f"turn {run.turn} of {run.id} still needs result collection",
                "complete" if run.status != record.CLOSED else None,
                run=run.id,
            )
        if (
            run.last_variant == "complete"
            and self._saved_outcome(run).get("exit") is None
        ):
            raise RunError(
                exits.REFUSED,
                f"collection of turn {run.turn} of {run.id} was interrupted "
                "and its completed outcome is unavailable",
                run=run.id,
            )

    def _verified_session(self, run: Run) -> _Session:
        """Read the session, reporting an inconclusive probe as a refusal."""
        try:
            return _session_details(run.id, self.env)
        except (tmux.TmuxError, paths.RuntimeDirError, OSError) as error:
            raise RunError(
                exits.SESSION_GONE,
                f"cannot verify the session of {run.id}: {error}",
                run=run.id,
            ) from error

    def _check_close_session(
        self, run: Run, *, session: _Session | None = None
    ) -> None:
        """Require an idle session without foreign messages before closing."""
        if run.turn_state == record.SENT:
            raise RunError(
                exits.REFUSED,
                f"turn {run.turn} of {run.id} is running",
                "close",
                run=run.id,
            )
        driver = (
            self._driver(run.engine)
            if session is not None and run.engine == "opencode"
            else self._optional_driver(run.engine)
        )
        with self._engine_calls(run):
            idle = (
                driver.idle_state(run)
                if session is None
                else driver.close_activity(run, pane_live=session[0] == LIVE)
            )
        if idle is None:
            if session is None or session[0] != LIVE:
                return
            idle = engines.IdleState(engines.UNKNOWN, "cannot verify the live pane")
        if run.status == record.CLOSED:
            raise RunError(
                exits.REFUSED,
                f"cannot confirm the session of closed run {run.id} has ended",
                run=run.id,
            )
        if idle.state != engines.IDLE:
            raise RunError(
                exits.REFUSED,
                f"{run.id} is {idle.state}: {idle.reason}",
                "close",
                run=run.id,
            )
        self._check_foreign(run, driver, "close")

    def _end_session(self, run: Run, *, command_locked: bool = False) -> None:
        """End the driver, pane, scope and recorded descendants, then close."""
        self._stop_session(run)
        record.update(
            run,
            {"status": record.CLOSED, "ended_at": run.ended_at or time.time()},
            allow_closed=True,
        )
        self._finish_close(run, command_locked=command_locked)

    def _stop_session(
        self, run: Run, *, session: _Session | None = None
    ) -> tuple[str, ...]:
        """End the engine and its processes, returning shutdown warnings."""
        self._end_preparation(run)
        # Record the tree before ending the pane. The scope also holds
        # descendants whose parent links to the pane have already broken.
        pid = None
        if session is None:
            with contextlib.suppress(tmux.TmuxError):
                pid = tmux.pane_pid(run.id, env=self.env)
        else:
            _, pid = session
        found = [] if pid is None else processes.tree(pid)
        try:
            self._optional_driver(run.engine).close(run)
        except (engines.DriverError, tmux.TmuxError) as error:
            if session is not None:
                raise RunError(
                    exits.ENGINE_FAILED, f"cannot close {run.id}: {error}", run=run.id
                ) from error
            self._warn(f"emb run: {run.id}: {error}")
        with self._engine_calls(run):
            present = (
                self._session_state(run.id) != MISSING
                if session is None
                else session[0] != MISSING
            )
            if present:
                tmux.kill(run.id, env=self.env)
        left = processes.end(found)
        warnings = []
        if run.scoped:
            try:
                scope_left = scopes.end(run.id, env=self.env)
                left = sorted(
                    {pid for pid, start in found if processes.running((pid, start))}
                    | set(scope_left)
                )
            except scopes.ScopeError as error:
                warning = (
                    f"WARNING: cannot end scope {scopes.unit(run.id)}: {error}; "
                    f"end it with systemctl --user kill {scopes.unit(run.id)}"
                )
                self._warn(warning)
                warnings.append(warning)
        if left:
            warning = (
                f"emb run: {run.id}: processes still running after SIGKILL: "
                + ", ".join(str(pid) for pid in left)
            )
            self._warn(warning)
            warnings.append(
                warning + "\nInspect the listed processes and stop any still "
                "belonging to this run."
            )
        return tuple(warnings)

    def _finish_close(
        self, run: Run, *, command_locked: bool, strict_session: bool = False
    ) -> tuple[str, ...]:
        """Remove eligible detached or temporary files after the terminal save."""
        detached = self._remove_detached(
            run, command_locked=command_locked, strict_session=strict_session
        )
        temporary = self._remove_run_tmp(run, guarded=strict_session)
        self._say(f"closed {run.id}")
        return tuple(warning for warning in (detached, temporary) if warning)

    def _remove_run_tmp(self, run: Run, *, guarded: bool = False) -> str | None:
        """Remove a closed run's temporary folder and report removal errors."""
        try:
            if guarded:
                paths.remove_run_tmp_dir(run.id, self.env, require_owner=True)
            else:
                paths.remove_run_tmp_dir(run.id, self.env)
        except ValueError:
            # Older ids can be valid record names without a temporary suffix.
            if not guarded:
                raise
        except OSError as error:
            reason = str(error)
            if guarded:
                folder = paths.run_tmp_dir(run.id, self.env)
                reason = f"could not remove temporary files at {folder}: {error}"
            warning = f"WARNING: run {run.id}: {reason}"
            self._warn(warning)
            return warning
        return None

    def _remove_detached(
        self, run: Run, *, command_locked: bool = False, strict_session: bool = False
    ) -> str | None:
        unstarted = (
            run.preparation is not None
            and run.turn == 0
            and (
                (run.parent or {}).get("command") != "flow"
                or not run.read_only
                or run.preparation["state"] != "ok"
            )
        )
        if not unstarted and (not run.read_only or not run.detached):
            return None
        command_lock = (
            contextlib.nullcontext()
            if command_locked
            else self._turn_lock(run.id, "close")
        )
        try:
            with command_lock, record.record_lock(run):
                run = record.load(run.id, self.env)
                reason = worktree_removal_reason(run, strict_session=strict_session)
                if reason:
                    raise OSError(reason)
                with self._worktree_lock(Path(run.common or run.repo)):
                    if unstarted:
                        self._remove_unstarted(run)
                    elif strict_session:
                        # The guarded close reports temporary cleanup separately.
                        worktrees.remove_detached(run, remove_tmp=False)
                    else:
                        worktrees.remove_detached(run)
        except (RunError, record.RecordError, OSError) as error:
            kind = "run" if unstarted else "read-only run"
            warning = f"WARNING: {kind} {run.id}: {error}"
            self._warn(warning)
            return warning.partition("; to discard: ")[0]
        return None

    def _end_preparation(self, run: Run) -> None:
        """End a preparation group whose recorded process identity still matches."""
        preparation = run.preparation or {}
        pid, start = preparation.get("pid"), preparation.get("start")
        if pid is not None and start is not None:
            prepare.end_group(pid, start)

    def _remove_unstarted(self, run: Run) -> None:
        """Remove the owned worktree of a preparation run with no worker turn."""
        folder = Path(run.worktree)
        if (
            not run.common
            or folder.name != run.id
            or folder.resolve() == Path(run.repo).resolve()
            or (run.main and folder.resolve() == Path(run.main).resolve())
        ):
            raise OSError(f"cannot verify ownership of worktree {folder}")
        listing = self._git(run.common, "worktree", "list", "--porcelain", "-z")
        if listing.returncode:
            raise OSError(listing.stderr.strip() or "cannot list worktrees")
        entries = [part.split("\0") for part in listing.stdout.split("\0\0") if part]
        entry = next(
            (part for part in entries if part[0] == f"worktree {folder}"), None
        )
        if entry is None and not folder.exists():
            return
        expected = "detached" if run.read_only else f"branch refs/heads/{run.branch}"
        if (
            entry is None
            or expected not in entry
            or any(part.startswith("locked") for part in entry)
        ):
            raise OSError(f"cannot verify unlocked worktree {folder}")
        removed = self._git(
            run.common, "worktree", "remove", "--force", "--", str(folder)
        )
        if removed.returncode:
            raise OSError(removed.stderr.strip() or f"cannot remove {folder}")
        paths.remove_run_tmp_dir(run.id, self.env)

    def _optional_driver(self, engine: str) -> Driver:
        try:
            return self.load_driver(engine)
        except engines.DriverMissingError:
            return _SessionOnly()

    def status(self, run_id: str | None, *, as_json: bool = False) -> int:
        """Print one run's record, or every run's.

        Args:
            run_id: The run, or `None` for every run.
            as_json: Print JSON.

        Returns:
            The exit code.
        """
        self.status_next = None
        self.status_owner = []
        if run_id is not None:
            document, errors = self._document(self._load(run_id))
            for error in errors:
                self._warn(f"WARNING: {error}")
            self.status_next = document["next"]
            self._warn_parent([document])
            self._warn_waits([document])
            if document["step"] == "owner":
                self.status_owner.extend(document["owner_wait"])
            if as_json:
                self._say(json.dumps(document, indent=2))
            else:
                for key, value in document.items():
                    if key == "next":
                        continue
                    if key == "status" and document["parent_state"]["wait"]:
                        value = document["parent_state"]["wait"]
                    shown = value if isinstance(value, str) else json.dumps(value)
                    self._say(f"{key}: {shown}")
            return exits.OK
        runs, errors = record.list_runs(self.env)
        for error in errors:
            self._warn(f"emb run: skipped {error}")
        documents = []
        broken_runs = 0
        for run in runs:
            document, turn_errors = self._document(run)
            documents.append(document)
            if turn_errors:
                broken_runs += 1
        if broken_runs:
            counted = "1 run has" if broken_runs == 1 else f"{broken_runs} runs have"
            self._warn(
                f"WARNING: {counted} a turn result that cannot be read; "
                "emb run --status <run> names the file"
            )
        self._warn_parent(documents)
        self._warn_waits(documents)
        for document in documents:
            if document["step"] == "owner":
                self.status_owner.extend(document["owner_wait"])
        if as_json:
            self._say(json.dumps(documents, indent=2))
        else:
            for item in documents:
                status = item["parent_state"]["wait"] or item["status"]
                self._say(
                    f"{item['id']}  {status}  {item['session_state']}  "
                    f"turn {item['turn']}  {item['subject']}"
                )
        return exits.OK

    def _document(self, run: Run) -> tuple[dict[str, Any], list[record.RecordError]]:
        run = self._owner_state(run)
        parent = record.parent_state(run)
        turns, errors = record.turn_results(run)
        session_state = self._session_state(run.id)
        step, next_line = self.step(run, session_state)
        return {
            **run.to_json(),
            "session_state": session_state,
            "orphaned": parent.state == record.PARENT_ORPHANED,
            "waiting_for_flow": (
                parent.id if parent.state == record.PARENT_LEAD else None
            ),
            "parent_state": {
                "state": parent.state,
                "wait": record.parent_wait(parent),
                "next": record.parent_next(parent),
                "error": parent.error,
            },
            "turns": turns,
            "step": step,
            "next": next_line,
        }, errors

    def step(
        self, run: Run, session_state: str | None = None
    ) -> tuple[str, str | None]:
        """Derive a run's step using the core's session and collection checks.

        Args:
            run: The run record.
            session_state: An already observed session state, or None to read it.

        Returns:
            The step name and next line, without printing either.
        """
        try:
            needs_collection = self._needs_collection(run)
        except RunError:
            needs_collection = True
        return steps.derive(
            self._owner_state(run),
            session_state if session_state is not None else self._session_state(run.id),
            needs_collection,
            self._git,
        )

    def _warn_waits(self, documents: list[dict[str, Any]]) -> None:
        """Name each run whose open turn waits for the provider."""
        for document in documents:
            turns = document["turns"]
            if (
                not turns
                or document["status"] != record.RUNNING
                or document["turn_state"] != record.SENT
            ):
                continue
            wait = turns[-1].get("waiting")
            if wait:
                self._warn(
                    f"WARNING: run {document['id']} waits for the provider "
                    f"({wait['kind']}): {wait['message']}"
                )

    def _warn_parent(self, documents: list[dict[str, Any]]) -> None:
        """Name parent waits, unreadable parents and orphaned runs.

        A run its parent can still collect gets that parent's command as its
        `next:` line; only an orphaned run gets the recover-and-close line.
        """
        for document in documents:
            run_id = document["id"]
            held = document["parent_state"]
            parent = document["parent"]
            if held["wait"]:
                self._warn(f"WARNING: run {run_id} is {held['wait']}")
            elif held["state"] == record.PARENT_UNKNOWN:
                self._warn(
                    f"WARNING: run {run_id}: cannot read its parent "
                    f"{parent['command']} {parent['id']}: {held['error']}"
                )
            elif document["orphaned"]:
                starter = " ".join(
                    part for part in ("emb", parent["command"], parent["id"]) if part
                )
                self._warn(
                    f"WARNING: run {run_id} is orphaned: {starter} ended "
                    "without collecting it"
                )
                self._warn(
                    f"next: emb run --recover {run_id}, then emb run --close {run_id}"
                )
                continue
            if held["next"]:
                self._warn(f"next: {held['next']}")


@contextlib.contextmanager
def _preparation_signals() -> Iterator[None]:
    """End preparation on terminal shutdown as well as keyboard interruption."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def interrupt(signum: int, frame: FrameType | None) -> None:
        raise KeyboardInterrupt

    handlers = {}
    try:
        for signum in (signal.SIGTERM, signal.SIGHUP):
            handlers[signum] = signal.signal(signum, interrupt)
        yield
    finally:
        for signum, handler in handlers.items():
            signal.signal(signum, handler)


class _SessionOnly(Driver):
    """Reaches a session through tmux alone, for a run whose driver is gone."""

    def command(self, run: Run, first_message: str) -> LaunchSpec:
        raise engines.DriverError(f"Ember has no driver for {run.engine}")

    def ready(self, run: Run) -> bool:
        return False

    def wait(self, run: Run) -> TurnOutcome:
        raise engines.DriverError(f"Ember has no driver for {run.engine}")

    def idle_state(self, run: Run) -> engines.IdleState:
        return engines.IdleState(
            engines.UNKNOWN, f"Ember has no driver for {run.engine}"
        )

    def valid_effort(self, effort: str) -> bool:
        return False

    def default_effort(self, model: str) -> str | None:
        return None


def _start_failure(run: Run, error: Exception) -> RunError:
    """Return the exit of an unexpected failure while a run starts.

    A runtime folder or sandbox problem is 69; anything else is 1.
    """
    context: dict[str, object] = {"run": run.id, "engine": run.engine}
    if isinstance(error, (paths.RuntimeDirError, sandbox.SandboxError)):
        variant = "runtime" if isinstance(error, paths.RuntimeDirError) else None
        return RunError(exits.UNAVAILABLE, f"{run.id}: {error}", variant, **context)
    if isinstance(error, OSError):
        return RunError(exits.UNEXPECTED, f"{run.id}: {error}", None, **context)
    return RunError(
        exits.UNEXPECTED,
        f"{run.id}: unexpected error: {type(error).__name__}: {error}",
        None,
        **context,
    )


def _hash(path: Path) -> str | None:
    try:
        if not path.is_file() or path.is_symlink():
            return None
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1 << 16), b""):
                digest.update(block)
        return digest.hexdigest()
    except OSError:
        return None


def _close_quietly(driver: Driver, run: Run) -> None:
    """Stop the driver, pane, scope and descendants after a failed start.

    The start's failure is the one reported, so a clean-up error must not
    replace it.
    """
    found: list[processes.Process] = []
    with contextlib.suppress(Exception):
        pid = tmux.pane_pid(run.id, env=run.env)
        if pid is not None:
            found = processes.tree(pid)
    with contextlib.suppress(Exception):
        driver.close(run)
    with contextlib.suppress(Exception):
        if tmux.exists(run.id, env=run.env):
            tmux.kill(run.id, env=run.env)
    with contextlib.suppress(Exception):
        processes.end(found)
    if run.scoped:
        with contextlib.suppress(Exception):
            scopes.end(run.id, env=run.env)
