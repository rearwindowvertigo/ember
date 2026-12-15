"""Run records: one folder per run under Ember's state folder.

Each run has a folder `runs/<run id>/` in Ember's state folder, at mode 700,
holding `run.json` (mode 600, replaced atomically), `brief.md` and one
`turn-<n>.md` per reply and `turn-<n>.outcome.json` per turn result. Paths
are absolute strings and timestamps are seconds since the epoch.

Functions that locate run folders take an optional `env` mapping, which
defaults to `os.environ`.
"""

import contextlib
import fcntl
import json
import math
import os
import re
import secrets
import time
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any

from ember import choices, engines, paths, processes

RECORD_NAME = "run.json"
BRIEF_NAME = "brief.md"
LOCK_NAME = "run.lock"

STARTING = "starting"
RUNNING = "running"
WAITING = "waiting"
FAILED = "failed"
CLOSED = "closed"
STATUSES = (STARTING, RUNNING, WAITING, FAILED, CLOSED)
"""The values of `status`."""

SENT = "sent"
COLLECTED = "collected"
COMMITTED = "committed"
TURN_STATES = (SENT, COLLECTED, COMMITTED)
"""The values of `turn_state`."""

SELECTION_AUTO = "automatic"
SELECTION_OWNER = "owner_choice"
SELECTION_FALLBACK = "fallback"
SELECTION_DIRECT = "direct"
SELECTION_ORIGINS = (
    SELECTION_AUTO,
    SELECTION_OWNER,
    SELECTION_FALLBACK,
    SELECTION_DIRECT,
)
"""The ways a single-worker start chose its worker."""

SANDBOXES = ("codex", "bubblewrap", "none")
"""The values of `sandbox`: who provides the run's sandbox."""

PARENT_COMMANDS = ("gapcheck", "panel", "flow")
"""The Ember commands that start runs of their own and record themselves as parent."""

_PANEL_ID = re.compile(r"panel-\d{8}-\d{6}-[0-9a-f]{6}")
_FLOW_ID = re.compile(r"flow-\d{8}-\d{6}-[0-9a-f]{6}")
_ID = re.compile(r"[a-z0-9][a-z0-9-]{5,63}")


class RecordError(Exception):
    """A run record is missing or not valid."""

    def __init__(self, run_id: str, message: str) -> None:
        """Keep the run id with the message.

        Args:
            run_id: The run id.
            message: What is wrong.
        """
        super().__init__(f"{run_id}: {message}")
        self.run_id = run_id


class RecordMissingError(RecordError):
    """No run has this id."""


@dataclass(frozen=True)
class Run:
    """A run's record, with its folder and environment.

    The record stores its populated fields in `run.json` and keeps `folder`
    and `env` in memory.
    """

    id: str
    """The run id, `<engine>-<yyyymmdd>-<hhmmss>-<6 hex>`; also the tmux session."""

    engine: str
    """`codex`, `opencode` or `claude`."""

    model: str
    """The model."""

    effort: str | None
    """The effort, or `None` when the engine's own default applies."""

    read_only: bool
    """Whether the run edits nothing."""

    repo: str
    """The top of the checkout the lead named."""

    worktree: str
    """The worker's worktree; older read-only records name the source checkout."""

    branch: str | None
    """`ember/<engine>/<id>`, or `None` for a read-only run."""

    base: str | None
    """The commit the run started from; `None` in a checkout with no commit."""

    sandbox: str
    """Who provides the sandbox: `codex` (Codex's own), `bubblewrap` (Ember's)
    or `none`."""

    network: bool
    """Whether `worker.network` was `on` when the run started; every turn
    uses this value."""

    read: tuple[str, ...]
    """The run's own read-only paths, from `--read`."""

    read_effective: tuple[str, ...]
    """Every path the run may read: the `sandbox.read` setting when the run
    started, then the `--read` paths; every turn uses this list."""

    trailers: tuple[str, ...]
    """The trailer lines of each commit."""

    claim: str | None
    """The claim id the run read its menu with, or `None`."""

    status: str
    """`starting`, `running`, `waiting`, `failed` or `closed`."""

    turn: int
    """The current turn's number; 0 before the first message."""

    turn_state: str | None
    """`sent`, `collected` or `committed` for the current turn; `None` before
    the first message."""

    reply: str | None
    """The current turn's reply file, once collected."""

    expected_head: str | None
    """The expected checkout tip, including a flow reviewer after advancement."""

    started_at: float
    """When the run started."""

    updated_at: float
    """When the record last changed."""

    ended_at: float | None
    """When the session ended, or `None` while it is open."""

    last_exit: int | None
    """The exit code of the last command that finished a turn or failed it."""

    last_reason: str | None
    """The message of that exit, or the files a read-only turn changed."""

    commits: tuple[str, ...]
    """The commits the run made, oldest first."""

    subject: str
    """The brief's first non-empty line."""

    owner_wait: tuple[str, ...] = ()
    """Pending owner lines from the current turn or failure."""

    owner_read: tuple[str, ...] = ()
    """One suggested sandbox.read value per owner line, or an empty string."""

    owner_denied: tuple[str, ...] = ()
    """One resolved denied path per owner line, or an empty string."""

    answered_at: float | None = None
    """When the lead recorded the owner's answer, or None."""

    last_start_failure: bool = False
    """Whether the last exit happened before start completed."""

    last_variant: str | None = None
    """The variant of last_exit, or None for older records and default exits."""

    capacity_retries: int = 2
    """The retry limit saved at start."""

    capacity_wait: int = 30
    """Seconds before each capacity resend, saved at start."""

    base_branch: str | None = None
    """The source checkout's branch when the run started, or None if detached."""

    main: str | None = None
    """The main checkout at start; None for a bare repository or an older record."""

    common: str | None = None
    """The common git folder at start; None in records written before this field."""

    detached: bool = False
    """Whether Ember owns a detached worktree for this read-only run."""

    preserve_ignored: bool = False
    """Whether cleanup must keep ignored files in the review checkout."""

    last_screen_change_at: float | None = None
    """When a wait loop last observed a changed screen, or None before activity."""

    sandbox_paths: dict[str, Any] = field(default_factory=dict)
    """Launch-time hidden paths, resolved names and credential inventory."""

    parent: dict[str, Any] | None = None
    """The Ember command that started the run, from `parent()`; None for `emb run`."""

    preparation: dict[str, Any] | None = None
    """Preparation state, command, process identity and result, when configured."""

    start_argv: tuple[str, ...] = ()
    """The start command with its saved brief, for a preparation retry."""

    continues: str | None = None
    """The earlier run whose branch this run was cut from, or None."""

    fallback_from: str | None = None
    """The run that a provider error ended and that this run replaces, or None."""

    scoped: bool = False
    """Whether the worker session runs in its own systemd user scope."""

    folder: Path = field(default=Path(), compare=False)
    """The run's folder."""

    env: Mapping[str, str] = field(default_factory=dict, compare=False, repr=False)
    """The environment the run's commands use."""

    speed: str | None = None
    """The Codex tier at start, or None for other engines and older records."""

    selection_origin: str | None = None
    """How a single-worker start chose its worker, if recorded."""

    acknowledgement_reason: str | None = None
    """Why the owner acknowledged the run as orphaned, if recorded."""

    acknowledged_at: float | None = None
    """When the owner acknowledged the run and closed it, if recorded."""

    shutdown_warnings: tuple[str, ...] = ()
    """Process warnings recorded when the run was acknowledged and closed."""

    def to_json(self) -> dict[str, Any]:
        """Return the stored fields as a JSON-ready dict.

        Returns:
            The stored record with tuples as lists and the full OpenCode model
            id marker. Empty preparation, start arguments, run links, speed and
            selection origin are omitted, as are unset acknowledgement fields
            and an inactive preservation flag.
        """
        result: dict[str, Any] = {}
        for item in fields(self):
            if item.name in ("folder", "env"):
                continue
            value = getattr(self, item.name)
            if value is None and item.name in (
                "acknowledgement_reason",
                "acknowledged_at",
            ):
                continue
            if not value and item.name in (
                "preparation",
                "start_argv",
                "continues",
                "fallback_from",
                "speed",
                "selection_origin",
                "preserve_ignored",
                "shutdown_warnings",
            ):
                continue
            result[item.name] = list(value) if isinstance(value, tuple) else value
        result[choices.OPENCODE_ID_FORMAT] = 1
        return result


_STR = (str,)
_TYPES: dict[str, tuple[tuple[type, ...], bool]] = {
    "id": (_STR, False),
    "engine": (_STR, False),
    "model": (_STR, False),
    "effort": (_STR, True),
    "speed": (_STR, True),
    "read_only": ((bool,), False),
    "repo": (_STR, False),
    "worktree": (_STR, False),
    "branch": (_STR, True),
    "base": (_STR, True),
    "capacity_retries": ((int,), False),
    "capacity_wait": ((int,), False),
    "base_branch": (_STR, True),
    "main": (_STR, True),
    "common": (_STR, True),
    "detached": ((bool,), False),
    "preserve_ignored": ((bool,), False),
    "scoped": ((bool,), False),
    "last_screen_change_at": ((int, float), True),
    "parent": ((dict,), True),
    "preparation": ((dict,), True),
    "start_argv": ((list,), False),
    "selection_origin": (_STR, True),
    "continues": (_STR, True),
    "fallback_from": (_STR, True),
    "sandbox": (_STR, False),
    "sandbox_paths": ((dict,), False),
    "network": ((bool,), False),
    "read": ((list,), False),
    "read_effective": ((list,), False),
    "trailers": ((list,), False),
    "claim": (_STR, True),
    "status": (_STR, False),
    "turn": ((int,), False),
    "turn_state": (_STR, True),
    "reply": (_STR, True),
    "expected_head": (_STR, True),
    "started_at": ((int, float), False),
    "updated_at": ((int, float), False),
    "ended_at": ((int, float), True),
    "acknowledgement_reason": (_STR, True),
    "acknowledged_at": ((int, float), True),
    "shutdown_warnings": ((list,), False),
    "last_exit": ((int,), True),
    "last_reason": (_STR, True),
    "last_variant": (_STR, True),
    "last_start_failure": ((bool,), False),
    "owner_wait": ((list,), False),
    "owner_read": ((list,), False),
    "owner_denied": ((list,), False),
    "answered_at": ((int, float), True),
    "commits": ((list,), False),
    "subject": (_STR, False),
}
"""Each stored field's JSON types and whether it may be null."""

_OUTCOME_TYPES: dict[str, tuple[type, ...]] = {
    "exit": (int,),
    "state": (str,),
    "reason": (str,),
    "provider_error": (bool,),
    "signed_out": (bool,),
    "incomplete": (str,),
    "seconds": (int, float),
    "denied_paths": (list,),
}


def outcome_path(run: Run, turn: int) -> Path:
    """Return the file holding a turn's result.

    Args:
        run: The run.
        turn: The turn number.

    Returns:
        The outcome file's path.
    """
    return run.folder / f"turn-{turn}.outcome.json"


def _nonnegative_number(value: object) -> bool:
    """Return whether a JSON value is a finite nonnegative number."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return value >= 0 and math.isfinite(value)
    except OverflowError:
        return False


def load_outcome(run: Run, turn: int) -> dict[str, Any]:
    """Read a turn's result, with null exit and seconds for older records.

    Args:
        run: The run.
        turn: The turn number.

    Returns:
        The result's fields.

    Raises:
        RecordError: The outcome file is missing, unreadable or malformed.
    """
    path = outcome_path(run, turn)
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as error:
        raise RecordError(run.id, f"cannot read {path}: {error}") from error
    if not isinstance(value, dict):
        raise RecordError(run.id, f"{path} is not an object")
    value = {"exit": None, "seconds": None, "denied_paths": [], **value}
    result: dict[str, Any] = {}
    for key, types in _OUTCOME_TYPES.items():
        if key not in value:
            raise RecordError(run.id, f"{path} has no {key}")
        item = value[key]
        if item is not None and (
            not isinstance(item, types)
            or (isinstance(item, bool) and bool not in types)
        ):
            raise RecordError(run.id, f"{path} has an invalid {key}")
        result[key] = item
    denials = result["denied_paths"]
    if not isinstance(denials, list) or not all(
        isinstance(item, dict)
        and isinstance(item.get("path"), str)
        and Path(item["path"]).is_absolute()
        and item.get("reason")
        in ("hidden", "startup file", "secret location", "protected")
        and (
            item.get("allow_path") is None
            or (
                isinstance(item["allow_path"], str)
                and Path(item["allow_path"]).is_absolute()
            )
        )
        and (item["reason"] == "hidden" or item.get("allow_path") is None)
        for item in denials
    ):
        raise RecordError(run.id, f"{path} has invalid denied_paths")
    if result["state"] not in (None, engines.DONE, engines.FAILED):
        raise RecordError(run.id, f"{path} has an invalid state")
    if result["state"] is None and result["exit"] is not None:
        raise RecordError(run.id, f"{path} has no completed state")
    if result["state"] is not None:
        for key in ("provider_error", "signed_out"):
            if result[key] is None:
                raise RecordError(run.id, f"{path} has an invalid {key}")
    seconds = result["seconds"]
    if seconds is not None and not _nonnegative_number(seconds):
        raise RecordError(run.id, f"{path} has invalid seconds")
    if "provider_kind" in value:
        if value["provider_kind"] not in (None, *engines.PROVIDER_KINDS):
            raise RecordError(run.id, f"{path} has an invalid provider_kind")
        result["provider_kind"] = value["provider_kind"]
    for key in ("attempts", "retry_at", "retry_clock"):
        if key in value:
            result[key] = value[key]
    attempts = result.get("attempts", [])
    if not isinstance(attempts, list) or not all(
        isinstance(attempt, dict)
        and isinstance(attempt.get("id"), str)
        and type(attempt.get("sent")) is bool
        and type(attempt.get("sending")) is bool
        and attempt.get("provider_kind") in (None, *engines.PROVIDER_KINDS)
        and attempt.get("result") in (None, engines.DONE, engines.FAILED)
        and _nonnegative_number(attempt.get("seconds"))
        for attempt in attempts
    ):
        raise RecordError(run.id, f"{path} has invalid attempts")
    for key in ("retry_at", "retry_clock"):
        item = result.get(key)
        if item is not None and not _nonnegative_number(item):
            raise RecordError(run.id, f"{path} has invalid {key}")
    waiting = value.get("waiting")
    if waiting is not None:
        if not (
            isinstance(waiting, dict)
            and waiting.get("kind") in engines.PROVIDER_KINDS
            and isinstance(waiting.get("message"), str)
            and _nonnegative_number(waiting.get("since"))
        ):
            raise RecordError(run.id, f"{path} has an invalid waiting")
        result["waiting"] = {key: waiting[key] for key in ("kind", "message", "since")}
        if waiting.get("interrupted") is True:
            result["waiting"]["interrupted"] = True
    return result


def provider_wait(run: Run) -> dict[str, Any] | None:
    """Return the provider wait of a run's open turn.

    Args:
        run: The run.

    Returns:
        The saved wait's `kind`, `message` and `since`, the epoch time it
        began, with `interrupted` once Ember has interrupted the turn for
        it; `None` when the run is not running, its turn is not open, no
        wait is saved or the outcome cannot be read. During a capacity
        resend the outcome holds the earlier attempt's state, so the run's
        status and turn state decide, not the outcome's.
    """
    if run.status != RUNNING or run.turn_state != SENT or run.turn < 1:
        return None
    try:
        return load_outcome(run, run.turn).get("waiting")
    except RecordError:
        return None


CHAIN_LIMIT = 16
"""The most earlier runs followed from one run through a link field."""


def linked(run: Run, field_name: str) -> list[Run]:
    """Return the earlier runs a run points back to, the nearest first.

    Args:
        run: The run.
        field_name: `continues` or `fallback_from`.

    Returns:
        The runs reached by following the field, up to `CHAIN_LIMIT`; a run
        whose record cannot be read ends the chain.
    """
    found: list[Run] = []
    seen = {run.id}
    current = run
    while len(found) < CHAIN_LIMIT:
        name = getattr(current, field_name)
        if name is None or name in seen:
            break
        try:
            current = load(name, run.env)
        except RecordError:
            break
        seen.add(current.id)
        found.append(current)
    return found


def first_base(run: Run) -> str | None:
    """Return the base of the first run of a chain of continued runs."""
    earlier = linked(run, "continues")
    return earlier[-1].base if earlier else run.base


def work_tip(run: Run) -> str | None:
    """Return the tip of the work on a run's branch, its own or inherited.

    Returns:
        The run's last commit; for a run that continues another run's
        branch and made no commit, the tip it was cut from; otherwise None.
    """
    if run.commits:
        return run.commits[-1]
    return run.base if run.continues else None


def provider_kind(run: Run) -> str:
    """Return the provider kind of a run's last turn, `outage` when unknown."""
    try:
        turns, _ = turn_results(run)
    except OSError, RecordError:
        return "outage"
    kind = turns[-1].get("provider_kind") if turns else None
    return kind if isinstance(kind, str) else "outage"


def turn_results(run: Run) -> tuple[list[dict[str, Any]], list[RecordError]]:
    """Read one result per recorded turn, oldest first.

    Args:
        run: The run.

    Returns:
        The numbered results and errors. A broken outcome has null fields.
    """
    results: list[dict[str, Any]] = []
    errors: list[RecordError] = []
    for turn in range(1, run.turn + 1):
        try:
            outcome = load_outcome(run, turn)
        except RecordError as error:
            errors.append(error)
            outcome = dict.fromkeys(_OUTCOME_TYPES)
        results.append({"turn": turn, **outcome})
    return results, errors


def run_denials(run: Run) -> list[dict[str, Any]]:
    """Return denied paths with the run and turn that reported each one."""
    turns, _ = turn_results(run)
    return [
        {**item, "run": run.id, "turn": turn["turn"]}
        for turn in turns
        for item in (turn.get("denied_paths") or [])
    ]


def referenced_denials(
    run_ids: Iterable[str | None],
    env: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Read the union of denials from referenced runs, tolerating old records."""
    result: list[dict[str, Any]] = []
    for run_id in dict.fromkeys(run_ids):
        if not run_id:
            continue
        with contextlib.suppress(RecordError):
            result.extend(run_denials(load(run_id, env)))
    return result


def check_id(run_id: object) -> str:
    """Check a run id.

    Args:
        run_id: The id.

    Returns:
        The id.

    Raises:
        RecordError: The id does not match `[a-z0-9][a-z0-9-]{5,63}`.
    """
    if not isinstance(run_id, str) or _ID.fullmatch(run_id) is None:
        raise RecordError(str(run_id), "not a valid run id")
    return run_id


def new_id(engine: str, now: float | None = None) -> str:
    """Return a new run id.

    Args:
        engine: The engine.
        now: The time; `None` for the current time.

    Returns:
        `<engine>-<yyyymmdd>-<hhmmss>-<6 hex>`, in UTC.
    """
    stamp = time.strftime(
        "%Y%m%d-%H%M%S", time.gmtime(time.time() if now is None else now)
    )
    return check_id(f"{engine}-{stamp}-{secrets.token_hex(3)}")


def run_dir(run_id: str, env: Mapping[str, str] | None = None) -> Path:
    """Return a run's folder without creating it.

    Args:
        run_id: The run id.
        env: The environment; `None` reads `os.environ`.

    Returns:
        `runs/<run id>` in Ember's state folder.

    Raises:
        RecordError: The id is not valid.
    """
    return paths.runs_dir(env) / check_id(run_id)


def make_run_dir(run_id: str, env: Mapping[str, str] | None = None) -> Path:
    """Create a run's folder at mode 700.

    Args:
        run_id: The run id.
        env: The environment; `None` reads `os.environ`.

    Returns:
        The folder.
    """
    folder = run_dir(run_id, env)
    return paths.ensure_private_dir(folder, root=paths.state_dir(env))


def _env(env: Mapping[str, str] | None) -> Mapping[str, str]:
    return os.environ if env is None else env


def from_json(value: object, folder: Path, env: Mapping[str, str] | None = None) -> Run:
    """Build a run from the content of `run.json`.

    Args:
        value: The parsed JSON.
        folder: The run's folder; its name must be the run id.
        env: The environment; `None` reads `os.environ`.

    Returns:
        The run.

    Raises:
        RecordError: A field is missing, has the wrong type or an unknown
            value, or the id does not match the folder.
    """
    name = folder.name
    if not isinstance(value, dict):
        raise RecordError(name, "run.json is not an object")
    value = {
        "owner_wait": [],
        "owner_read": [],
        "owner_denied": [],
        "answered_at": None,
        "last_variant": None,
        "last_start_failure": False,
        "sandbox_paths": {},
        "capacity_retries": 2,
        "capacity_wait": 30,
        "base_branch": None,
        "main": None,
        "common": None,
        "detached": False,
        "preserve_ignored": False,
        "scoped": False,
        "last_screen_change_at": None,
        "parent": None,
        "preparation": None,
        "start_argv": [],
        "continues": None,
        "fallback_from": None,
        "speed": None,
        "selection_origin": None,
        "acknowledgement_reason": None,
        "acknowledged_at": None,
        "shutdown_warnings": [],
        **value,
    }
    values: dict[str, Any] = {}
    for key, (types, nullable) in _TYPES.items():
        if key not in value:
            raise RecordError(name, f"run.json has no {key}")
        item = value[key]
        if item is None and nullable:
            values[key] = None
            continue
        if isinstance(item, bool) and bool not in types:
            raise RecordError(name, f"run.json has an invalid {key}")
        if not isinstance(item, types):
            raise RecordError(name, f"run.json has an invalid {key}")
        if isinstance(item, list):
            if not all(isinstance(entry, str) for entry in item):
                raise RecordError(name, f"run.json has an invalid {key}")
            item = tuple(item)
        values[key] = item
    from ember import sandbox

    if not sandbox.valid_snapshot(values["sandbox_paths"]):
        raise RecordError(name, "run.json has invalid sandbox_paths")
    if not 0 <= values["capacity_retries"] <= 10:
        raise RecordError(name, "run.json has an invalid capacity_retries")
    if not 5 <= values["capacity_wait"] <= 600:
        raise RecordError(name, "run.json has an invalid capacity_wait")
    if values["id"] != name:
        raise RecordError(name, "run.json names another run")
    if values["sandbox"] not in SANDBOXES:
        raise RecordError(name, "run.json has an invalid sandbox")
    if values["speed"] is not None and (
        values["engine"] != "codex" or values["speed"] not in choices.SPEEDS
    ):
        raise RecordError(name, "run.json has an invalid speed")
    if values["selection_origin"] not in (None, *SELECTION_ORIGINS):
        raise RecordError(name, "run.json has an invalid selection_origin")
    if values["status"] not in STATUSES:
        raise RecordError(name, "run.json has an invalid status")
    if values["turn_state"] is not None and values["turn_state"] not in TURN_STATES:
        raise RecordError(name, "run.json has an invalid turn_state")
    if values["parent"] is not None and not _valid_parent(values["parent"]):
        raise RecordError(name, "run.json has an invalid parent")
    if values["preparation"] is not None and not _valid_preparation(
        values["preparation"]
    ):
        raise RecordError(name, "run.json has an invalid preparation")
    if values["answered_at"] is not None and not _nonnegative_number(
        values["answered_at"]
    ):
        raise RecordError(name, "run.json has an invalid answered_at")
    acknowledged = values["acknowledged_at"]
    reason = values["acknowledgement_reason"]
    if (
        acknowledged is not None or reason is not None or values["shutdown_warnings"]
    ) and (
        not _nonnegative_number(acknowledged)
        or not reason
        or not reason.strip()
        or values["status"] != CLOSED
    ):
        raise RecordError(name, "run.json has an invalid acknowledgement")
    for key in (
        "started_at",
        "updated_at",
        "ended_at",
        "last_screen_change_at",
        "answered_at",
        "acknowledged_at",
    ):
        if values[key] is not None:
            values[key] = float(values[key])
    if choices.OPENCODE_ID_FORMAT not in value and values["engine"] == "opencode":
        values["model"] = choices.full_opencode_id(values["model"])
    return Run(**values, folder=folder, env=_env(env))


def _valid_preparation(value: dict[str, Any]) -> bool:
    """Check preparation state and the identity used for process cleanup."""
    if value.get("state") not in (
        "running",
        "ok",
        "failed",
        "timeout",
        "interrupted",
        "not-started",
    ):
        return False
    if not isinstance(value.get("command"), str) or not isinstance(
        value.get("log"), str
    ):
        return False
    for key in ("pid", "start"):
        item = value.get(key)
        if item is not None and (type(item) is not int or item < 1):
            return False
    if (value.get("pid") is None) != (value.get("start") is None):
        return False
    if value["state"] == "running":
        return True
    return (
        (value.get("exit") is None or type(value["exit"]) is int)
        and _nonnegative_number(value.get("seconds"))
        and isinstance(value.get("left_behind"), list)
        and all(isinstance(path, str) for path in value["left_behind"])
        and (value.get("message") is None or isinstance(value["message"], str))
    )


def _valid_parent(value: dict[str, Any]) -> bool:
    """Return whether a stored parent has the shape `parent()` writes."""
    return (
        set(value) == {"command", "id", "pid", "start"}
        and value["command"] in PARENT_COMMANDS
        and (value["id"] is None or isinstance(value["id"], str))
        and all(
            isinstance(value[key], int) and not isinstance(value[key], bool)
            for key in ("pid", "start")
        )
    )


def parent(command: str, parent_id: str | None = None) -> dict[str, Any] | None:
    """Return the parent entry for a run that this process starts.

    Args:
        command: The starting command, one of `PARENT_COMMANDS`.
        parent_id: The flow or panel id; `None` for a gap check.

    Returns:
        The command, the id, and this process's id and start time in clock
        ticks since boot; `None` when `/proc` cannot identify this process.
    """
    found = processes.current()
    if found is None:
        return None
    return {"command": command, "id": parent_id, "pid": found[0], "start": found[1]}


OPEN = (STARTING, RUNNING, WAITING)
"""The statuses of a run that a parent command may still collect."""

PARENT_NONE = "none"
PARENT_LIVE = "live"
PARENT_LEAD = "lead"
PARENT_RESUME = "resume"
PARENT_ORPHANED = "orphaned"
PARENT_UNKNOWN = "unknown"
PARENT_STATES = (
    PARENT_NONE,
    PARENT_LIVE,
    PARENT_LEAD,
    PARENT_RESUME,
    PARENT_ORPHANED,
    PARENT_UNKNOWN,
)
"""The values of `ParentState.state`."""


@dataclass(frozen=True)
class ParentState:
    """Who holds an open run now, read from its parent's record and lock.

    `state` is one of `PARENT_STATES`:

    - `none`: the run is not open, or `emb run` started it.
    - `live`: a process of the parent command is running and holds the run.
    - `lead`: the parent flow is stopped for the lead's answer.
    - `resume`: the parent flow or panel still lists the run and can collect
      it once it is resumed or recovered, but no process of it is running.
    - `orphaned`: no running or resumable parent holds the run.
    - `unknown`: the parent's record or process identity cannot be verified.
    """

    state: str
    command: str | None = None
    id: str | None = None
    status: str | None = None
    """The parent record's status, if available."""
    ended_at: float | None = None
    """When the parent record ended, or else when it last changed, for `resume`."""
    ended: bool = False
    """Whether `ended_at` is the parent's end rather than its last change."""
    error: str | None = None
    """Why ownership cannot be verified, for `unknown`."""


def _flow_runs(flow: Mapping[str, Any]) -> set[str]:
    """Return the runs a flow collects or closes when it runs again."""
    found = set()
    for task in flow["tasks"]:
        effect = task.get("answer_effect") or {}
        for value in (
            task.get("writer_run"),
            task.get("reviewer_run"),
            effect.get("run"),
            effect.get("preparation_run"),
            effect.get("reviewer_run"),
        ):
            if isinstance(value, str):
                found.add(value)
    return found


def _panel_runs(panel: Mapping[str, Any]) -> set[str]:
    """Return the runs `emb panel --recover` collects."""
    from ember.panels import record as panels

    return {
        member["run"]
        for member in panel["members"]
        if member["run"] and member["status"] in (*panels.UNFINISHED, "pending")
    }


def parent_state(
    run: Run, proc_locks: Path | None = None, *, locked_parent: str | None = None
) -> ParentState:
    """Return who holds an open run, without writing or locking anything.

    A gap check, and a parent with no id, owns its run only while the
    process that started it runs. A flow or a panel owns a run while its
    record lists the run as one it collects again; then its lifetime lock
    or the starting process says whether a process of it runs now. A done
    flow and a done panel resume nothing. A process id reused by another
    process does not count, because the start time is compared too.

    Args:
        run: The run.
        proc_locks: The kernel's lock table; `None` reads `/proc/locks`.
        locked_parent: The parent whose lifetime lock this caller already holds.

    Returns:
        The parent state.
    """
    if run.parent is None or run.status not in OPEN:
        return ParentState(PARENT_NONE)
    from ember import locks

    command, parent_id = run.parent["command"], run.parent["id"]
    try:
        starter = processes.running(
            (run.parent["pid"], run.parent["start"]), strict=True
        )
    except ValueError as error:
        starter = None
        fallback = ParentState(PARENT_UNKNOWN, command, parent_id, error=str(error))
    else:
        fallback = ParentState(
            PARENT_LIVE if starter else PARENT_ORPHANED, command, parent_id
        )
    if parent_id is None or command not in ("flow", "panel"):
        return fallback
    if command == "flow":
        from ember.flows import record as flows

        if not flows.is_flow_id(parent_id):
            return fallback
        try:
            owner = flows.load(parent_id, run.env)
        except flows.FlowMissingError:
            return fallback
        except flows.FlowError as error:
            if starter:
                return fallback
            return ParentState(PARENT_UNKNOWN, command, parent_id, error=str(error))
        listed = run.id in _flow_runs(owner)
        resumable = owner["status"] != "done"
    else:
        from ember.panels import record as panels

        if not panels.is_panel_id(parent_id):
            return fallback
        try:
            owner = panels.load(parent_id, run.env)
        except panels.PanelMissingError:
            return fallback
        except panels.PanelError as error:
            if starter:
                return fallback
            return ParentState(PARENT_UNKNOWN, command, parent_id, error=str(error))
        listed = run.id in _panel_runs(owner)
        resumable = owner["status"] != "done"
    status = owner["status"]
    if not listed:
        return replace(fallback, status=status)
    if command == "flow" and status == "stopped":
        return ParentState(PARENT_LEAD, command, parent_id, status)
    held = parent_id != locked_parent and locks.lifetime_held(
        parent_id, run.env, locks.PROC_LOCKS if proc_locks is None else proc_locks
    )
    if starter or held:
        return ParentState(PARENT_LIVE, command, parent_id, status)
    if starter is None:
        return replace(fallback, status=status)
    if not resumable:
        return ParentState(PARENT_ORPHANED, command, parent_id, status)
    ended = owner.get("ended_at") is not None
    return ParentState(
        PARENT_RESUME,
        command,
        parent_id,
        status,
        owner["ended_at"] if ended else owner["updated_at"],
        ended,
    )


def _ago(seconds: float) -> str:
    """Return an age in minutes, hours or days: "1 min", "5 h", "3 days"."""
    minutes = max(1, int(seconds // 60))
    if minutes < 60:
        return f"{minutes} min"
    hours = minutes // 60
    if hours < 48:
        return f"{hours} h"
    return f"{hours // 24} days"


def parent_wait(state: ParentState, now: float | None = None) -> str | None:
    """Describe what a held run waits for, or `None` when it waits for nothing.

    Args:
        state: The run's parent state.
        now: The current time; `None` reads the clock.

    Returns:
        "waiting for the lead's answer to flow <id>", or "waiting for flow
        <id> to resume (failed 3 days ago)" or "waiting for panel <id> to
        recover (last updated 5 min ago)"; `None` for every other state.
    """
    if state.state == PARENT_LEAD:
        return f"waiting for the lead's answer to flow {state.id}"
    if state.state != PARENT_RESUME or state.ended_at is None:
        return None
    verb = "resume" if state.command == "flow" else "recover"
    age = _ago((time.time() if now is None else now) - state.ended_at)
    when = f"{state.status} {age} ago" if state.ended else f"last updated {age} ago"
    return f"waiting for {state.command} {state.id} to {verb} ({when})"


def parent_next(state: ParentState) -> str | None:
    """Return the command that lets a held run's parent collect it again."""
    if state.state == PARENT_RESUME:
        if state.command == "flow":
            return f"emb flow --resume {state.id}"
        return f"emb panel --recover {state.id}"
    if (
        state.state == PARENT_UNKNOWN
        and state.id is not None
        and state.command in ("flow", "panel")
    ):
        return f"emb {state.command} --status {state.id}"
    return None


def waiting_for_flow(run: Run) -> str | None:
    """Return the parent flow id when an open run awaits the lead's flow answer.

    The flow must list the run as one it collects again. Missing or
    unreadable flow records do not establish a lead stop.
    """
    state = parent_state(run)
    return state.id if state.state == PARENT_LEAD else None


def orphaned(run: Run) -> bool:
    """Return whether no running or resumable parent holds an open run.

    A run started by `emb run` has no parent and is never orphaned. A flow
    or a panel that lists the run and can still run again holds it, also
    while no process of it runs; `parent_state` describes the rules.

    Args:
        run: The run.

    Returns:
        True when `parent_state(run).state` is `orphaned`.
    """
    return parent_state(run).state == PARENT_ORPHANED


def load(run_id: str, env: Mapping[str, str] | None = None) -> Run:
    """Read a run's record.

    Args:
        run_id: The run id.
        env: The environment; `None` reads `os.environ`.

    Returns:
        The run.

    Raises:
        RecordMissingError: No run has this id.
        RecordError: The id or the record is not valid.
    """
    folder = run_dir(run_id, env)
    try:
        text = (folder / RECORD_NAME).read_text(encoding="utf-8")
    except FileNotFoundError as error:
        raise RecordMissingError(run_id, "no such run") from error
    except (OSError, UnicodeDecodeError) as error:
        raise RecordError(run_id, f"cannot read run.json: {error}") from error
    try:
        value = json.loads(text)
    except ValueError as error:
        raise RecordError(run_id, "run.json is not valid JSON") from error
    return from_json(value, folder, env)


def write_private(path: Path, text: str) -> None:
    """Replace a file atomically with private content.

    The text goes to a mode 600 temporary file in the same folder, which is
    then renamed over `path`.

    Args:
        path: The file.
        text: The content.
    """
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{time.monotonic_ns()}")
    try:
        fd = paths.open_private_file(temporary, os.O_WRONLY | os.O_TRUNC)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def write_once(path: Path, text: str) -> bool:
    """Write a private file unless it exists.

    Args:
        path: The file.
        text: The content.

    Returns:
        `True` if the file was written, `False` if it existed.
    """
    if path.exists():
        return False
    write_private(path, text)
    return True


def save(run: Run) -> None:
    """Write a run's record atomically.

    Args:
        run: The run; its folder must exist.
    """
    text = json.dumps(run.to_json(), indent=2) + "\n"
    write_private(run.folder / RECORD_NAME, text)


@contextlib.contextmanager
def record_lock(run: Run) -> Iterator[None]:
    """Hold the run's record lock, which serializes changes to `run.json`.

    Yields:
        Nothing, while the lock is held.
    """
    fd = paths.open_private_file(run.folder / LOCK_NAME)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


class RunClosedError(Exception):
    """The run was closed while a command was working on it."""


def update(
    run: Run, changes: Mapping[str, object], *, allow_closed: bool = False
) -> Run:
    """Change fields of a run's stored record under its record lock.

    The record is read again under the lock, so a change made by another
    command, such as a close, is kept.

    Args:
        run: The run.
        changes: The fields to change, by name.
        allow_closed: Change a closed record too.

    Returns:
        The run as saved, with `updated_at` set to now.

    Raises:
        RunClosedError: The stored record is closed and `allow_closed` is
            false.
        RecordError: The stored record is missing or not valid.
    """
    with record_lock(run):
        current = load(run.id, run.env)
        if current.status == CLOSED and not allow_closed:
            raise RunClosedError(f"{run.id} was closed")
        values: dict[str, Any] = {**changes, "updated_at": time.time()}
        changed = replace(current, **values)
        save(changed)
    return changed


def is_run_folder(name: str) -> bool:
    """Return whether a folder name can hold a published run record.

    Args:
        name: The folder's name.

    Returns:
        False for temporary creation, flow or panel folders, True otherwise.
    """
    return not (
        name.startswith(paths.CREATION_TMP_PREFIX)
        or _FLOW_ID.fullmatch(name)
        or _PANEL_ID.fullmatch(name)
    )


def list_runs(
    env: Mapping[str, str] | None = None,
) -> tuple[list[Run], list[RecordError]]:
    """Read run records, skipping temporary creation, flow and panel folders.

    Args:
        env: The environment; `None` reads `os.environ`.

    Returns:
        The runs, oldest first, and an error for each folder whose record is
        missing or not valid.
    """
    root = paths.runs_dir(env)
    try:
        names = sorted(entry.name for entry in root.iterdir() if entry.is_dir())
    except FileNotFoundError:
        return [], []
    runs: list[Run] = []
    errors: list[RecordError] = []
    for name in names:
        if not is_run_folder(name):
            continue
        try:
            runs.append(load(name, env))
        except RecordError as error:
            errors.append(error)
    runs.sort(key=lambda run: (run.started_at, run.id))
    return runs, errors
