"""Ask panel members, report their answers and recover unfinished turns.

Exit 83 reports a member that did not answer or changed paths. Other exits
use ember.runs.exits.
"""

import argparse
import contextlib
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from types import FrameType
from typing import Any, TextIO

from ember import choices, db, paths
from ember.gapcheck.command import GIT_LOCATION
from ember.panels import brief, members, record, run, source
from ember.runs import exits
from ember.runs import record as runs
from ember.runs.core import STALL_MINUTES, Core, RunError

SOME_FAILED = 83
TIMEOUT_MINUTES = 30.0


class CommandError(Exception):
    """A command diagnostic with its exit code and action."""

    def __init__(self, code: int, message: str, line: str) -> None:
        """Keep the diagnostic and its next or owner line."""
        super().__init__(message)
        self.code = code
        self.line = line


def _usage(args: argparse.Namespace) -> str:
    """Require one mode and reject options that do not apply to it."""
    modes = [
        name
        for name in ("question_file", "status", "recover", "retry", "close")
        if getattr(args, name) is not None
    ]
    problem = None
    if len(modes) != 1:
        problem = (
            "give exactly one of --question-file, --status, --recover, "
            "--retry or --close"
        )
    elif modes[0] != "question_file" and (
        args.dir is not None
        or args.member
        or args.claim is not None
        or args.read
        or args.dry_run
        or args.question_only
    ):
        problem = (
            "--dir, --member, --claim, --read, --dry-run and --question-only "
            "need --question-file"
        )
    elif args.question_only and (args.dir is not None or args.read):
        problem = "--question-only cannot be used with --dir or --read"
    elif (args.stall is not None or args.timeout is not None) and (
        modes[0] in ("status", "close") or args.dry_run
    ):
        problem = (
            "--stall and --timeout need a start without --dry-run, --recover or --retry"
        )
    if problem:
        raise CommandError(exits.USAGE, problem, members.HELP_LINE)
    return modes[0]


@contextlib.contextmanager
def stop_handlers(stop: threading.Event) -> Iterator[None]:
    """Set the stop event on signals and restore the main thread's handlers."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def handle(signum: int, frame: FrameType | None) -> None:
        """Request finalization without interrupting a record write."""
        stop.set()

    previous = {}
    try:
        for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            previous[signum] = signal.signal(signum, handle)
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def _input_error(path: Path, message: str) -> CommandError:
    """Describe an unreadable input with a quoted path inspection command."""
    return CommandError(
        exits.NO_INPUT, message, f"next: ls -l {shlex.quote(str(path))}"
    )


def _checkout(directory: str | None, question: Path, env: Mapping[str, str]) -> str:
    """Resolve the checkout top using the cleaned environment."""
    folder = Path(directory or ".").expanduser().absolute()
    if not folder.is_dir():
        raise _input_error(folder, f"not a directory: {folder}")
    command = f"emb panel --question-file {shlex.quote(str(question))}"
    try:
        result = subprocess.run(
            ["git", "-C", str(folder), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            env=env,
            timeout=60,
        )
    except OSError as error:
        raise CommandError(
            exits.UNAVAILABLE, f"git cannot run: {error}", "owner: install git"
        ) from error
    except subprocess.TimeoutExpired as error:
        raise CommandError(
            exits.UNEXPECTED, "git rev-parse timed out after 60s", members.HELP_LINE
        ) from error
    if result.returncode or not result.stdout.strip():
        raise CommandError(
            exits.NOT_A_CHECKOUT,
            f"not a git checkout: {folder}",
            f"next: {command} --dir <a folder in the checkout>, "
            "or use --question-only for a self-contained question",
        )
    return result.stdout.strip()


def _settings(claim: str | None, env: Mapping[str, str]) -> dict[str, Any]:
    """Read settings once and refuse invalid or expired claims."""
    try:
        settings = choices.read(claim, env=env)
    except choices.InvalidChoiceError as error:
        raise CommandError(64, str(error), exits.line(64, "claim") or "") from error
    except db.DatabaseError as error:
        raise CommandError(1, str(error), exits.line(1, "database") or "") from error
    if claim is not None and settings["claim"]["status"] in ("gone", "unknown"):
        raise CommandError(
            64,
            f"claim {claim} is {settings['claim']['status']}",
            exits.line(64, "claim") or "",
        )
    return settings


def _left_out(
    items: Sequence[Mapping[str, str]], out: TextIO, prefix: str = ""
) -> None:
    """Print every excluded saved member with its reason."""
    for item in items:
        print(f"{prefix}left out {item['value']}: {item['reason']}", file=out)


def _dry_run(
    top: str,
    selection: members.Selection,
    as_json: bool,
    out: TextIO,
    answers: Mapping[str, Mapping[str, Any]],
) -> None:
    """Print admitted members without allocating launch records.

    A Codex member's `speed` is the one a start gets from the settings now.
    """
    entries = [
        {
            "n": n,
            "engine": m.engine,
            "model": m.model,
            "effort": m.effort,
            "speed": choices.codex_speed(answers, m.model)
            if m.engine == "codex"
            else None,
            "source": m.source,
        }
        for n, m in enumerate(selection.members, 1)
    ]
    if as_json:
        print(
            json.dumps(
                {"dir": top, "members": entries, "left_out": selection.left_out},
                indent=2,
            ),
            file=out,
        )
        return
    print(f"checkout {top}", file=out)
    for item in entries:
        speed = f" · {item['speed']}" if item["speed"] else ""
        print(
            f"member {item['n']} {item['engine']}:{item['model']} · "
            f"{item['effort'] or 'default'}{speed} · {item['source']}",
            file=out,
        )
    _left_out(selection.left_out, out)


def _fresh_panel(panel: Mapping[str, Any], summary: Path) -> str:
    """Build a fresh invocation from the saved question and resolved members."""
    argv = [
        "emb",
        "panel",
        "--question-file",
        str(summary.parent / record.QUESTION_NAME),
    ]
    if panel.get("question_only"):
        argv.append("--question-only")
    else:
        argv.extend(("--dir", panel["dir"]))
    argv.extend(
        (
            "--stall",
            str(panel["stall_minutes"]),
            "--timeout",
            str(panel["timeout_minutes"]),
        )
    )
    for member in panel["members"]:
        value = f"{member['engine']}:{member['model']}"
        if member["effort"] is not None:
            value += f"@{member['effort']}"
        argv.extend(("--member", value))
    for path in panel["read"]:
        argv.extend(("--read", path))
    if panel["claim"] is not None:
        argv.extend(("--claim", panel["claim"]))
    return shlex.join(argv)


def _trust_block(root: str, affected: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Describe one trust refusal and every member it affects."""
    return {
        "kind": "codex_trust",
        "dir": root,
        "message": f"Codex does not trust {root}",
        "members": [
            {key: member[key] for key in ("n", "engine", "model")}
            for member in affected
        ],
    }


def _trust_blocks(
    panel: Mapping[str, Any], env: Mapping[str, str]
) -> list[dict[str, Any]]:
    """Group recorded failures that share the same trust requirement."""
    by_root: dict[str, list[Mapping[str, Any]]] = {}
    for member in panel["members"]:
        if root := run.trust_root(member, env):
            by_root.setdefault(root, []).append(member)
    return [_trust_block(root, affected) for root, affected in by_root.items()]


def _trust_action(
    blockers: Sequence[Mapping[str, Any]],
    *,
    planned: bool = False,
    retry: str | None = None,
) -> str:
    """Give the owner one trust action and the command that can follow it."""
    root = blockers[0]["dir"]
    if planned:
        line = (
            "owner: repeat the question-only command without --dry-run to create "
            f"{root}, then run codex there once and choose to trust the folder"
        )
    elif len(blockers) == 1:
        line = exits.line(exits.UNAVAILABLE, "trust", dir=root) or ""
    else:
        line = "owner: run codex once in each named folder and choose to trust it"
    return f"{line}; then run {retry}" if retry else line


def _print_trust_blocks(blockers: Sequence[Mapping[str, Any]], err: TextIO) -> None:
    """Print one message per folder, with member numbers and models."""
    for blocker in blockers:
        names = ", ".join(
            f"{member['n']} ({member['engine']}:{member['model']})"
            for member in blocker["members"]
        )
        print(f"emb panel: {blocker['message']}; affected members: {names}", file=err)


def _next(
    panel: Mapping[str, Any],
    summary: Path,
    blockers: Sequence[Mapping[str, Any]],
    env: Mapping[str, str],
) -> str:
    """Choose one action for complete answers, failures or unfinished members."""
    if blockers:
        retry = (
            f"emb panel --retry {panel['id']} unstarted"
            if run.unstarted(panel, env)
            else None
        )
        return _trust_action(blockers, retry=retry)
    if panel.get("admission") in ("preparing", "stopped"):
        logs = [
            path
            for member in panel["members"]
            if member["run"]
            for path in [summary.parent.parent / member["run"] / "prepare.log"]
            if path.is_file()
        ]
        inspect = (
            "inspect " + ", ".join(shlex.quote(str(path)) for path in logs) + ", then "
            if logs
            else ""
        )
        return f"next: {inspect}{_fresh_panel(panel, summary)}"
    if panel["exit"] == 0:
        return f"next: read {summary}, then compare the answers"
    unfinished = [m for m in panel["members"] if m["status"] in record.UNFINISHED]
    known = [m for m in unfinished if m["run"]]
    if known:
        return (
            f"next: emb panel --recover {panel['id']} "
            f"(collects {len(known)} unfinished members), or read {summary} now "
            "and close each open run with emb run --close <run> --force"
        )
    if unfinished or panel["exit"] == exits.INTERRUPTED:
        return (
            f"next: emb panel --status {panel['id']} and emb run --status; "
            "panel recovery cannot collect a member without a saved run id"
        )
    return (
        f"next: read {summary}; report each member that is not answered "
        "or changed paths to the owner"
    )


def _result(
    panel: Mapping[str, Any],
    env: Mapping[str, str],
    as_json: bool,
    out: TextIO,
    err: TextIO,
) -> int:
    """Print the final result and exactly one next action."""
    folder = record.folder(panel["id"], env)
    summary = folder / record.SUMMARY_NAME
    blockers = _trust_blocks(panel, env)
    line = _next(panel, summary, blockers, env)
    _print_trust_blocks(blockers, err)
    if as_json:
        result = {key: panel[key] for key in ("status", "exit", "dir", "left_out")}
        result.update(
            panel=panel["id"],
            folder=str(folder),
            summary=str(summary),
            members=[
                {key: value for key, value in m.items() if key != "attempts"}
                for m in panel["members"]
            ],
            next=line,
        )
        if blockers:
            result["blockers"] = blockers
        print(json.dumps(result, indent=2), file=out)
    else:
        _left_out(panel["left_out"], out)
        print(f"summary {summary}", file=out)
    if panel.get("admission") == "stopped":
        for member in panel["members"]:
            if member["run"]:
                saved = runs.load(member["run"], env)
                if saved.preparation is not None:
                    print(
                        f"member {member['n']} preparation log: "
                        f"{saved.preparation['log']}",
                        file=err,
                    )
    print(line, file=err)
    return panel["exit"]


def _load(
    panel_id: str, env: Mapping[str, str], missing_code: int = 64
) -> dict[str, Any]:
    """Report invalid or missing panel ids with the mode's exit code."""
    if not record.is_panel_id(panel_id):
        raise CommandError(
            missing_code, f"invalid panel id: {panel_id}", "next: emb panel --status"
        )
    try:
        return record.load(panel_id, env)
    except record.PanelMissingError as error:
        raise CommandError(
            missing_code, str(error), "next: emb panel --status"
        ) from error


def _close_result(
    panel_id: str,
    results: list[dict[str, Any]],
    as_json: bool,
    out: TextIO,
    err: TextIO,
) -> int:
    """Print each open run's close result and the aggregate exit."""
    code = 0 if all(item["closed"] for item in results) else exits.REFUSED
    line = f"next: emb panel --status {panel_id}"
    if as_json:
        print(
            json.dumps(
                {"panel": panel_id, "exit": code, "members": results, "next": line},
                indent=2,
            ),
            file=out,
        )
    else:
        for item in results:
            result = "closed" if item["closed"] else item["close_error"]
            print(f"member {item['n']} · run {item['run']} · {result}", file=out)
    print(line, file=err)
    return code


def _progress(panel: dict[str, Any], env: Mapping[str, str]) -> None:
    """Add run activity and current collection time to a status snapshot."""
    now = time.time()
    for member in panel["members"]:
        ids = [member.get("run"), *(a.get("run") for a in member["attempts"])]
        denials = list(member.get("denied_paths", []))
        for item in runs.referenced_denials(ids, env):
            if item not in denials:
                denials.append(item)
        member["denied_paths"] = denials
        member["last_screen_change_at"] = None
        if member["run"]:
            with contextlib.suppress(runs.RecordError):
                saved = runs.load(member["run"], env)
                member["last_screen_change_at"] = saved.last_screen_change_at
                member["speed"] = saved.speed
        if panel["status"] != "running" or member["status"] not in (
            "starting",
            "running",
        ):
            continue
        # A stall retry belongs to the same collection interval. Recovery and
        # replacement runs begin a new interval after the stored seconds.
        began = next(
            (
                attempt["at"]
                for attempt in reversed(member["attempts"])
                if attempt["kind"] in ("start", "recover", "retry")
            ),
            None,
        )
        if began is not None:
            member["seconds"] = (member["seconds"] or 0.0) + max(0.0, now - began)
    panel["denied_paths"] = [
        {**item, "member": member["n"]}
        for member in panel["members"]
        for item in member["denied_paths"]
    ]


def _status_member_line(member: Mapping[str, Any]) -> str:
    """Format member status with its last observed screen change."""
    activity = member["last_screen_change_at"]
    shown = "-" if activity is None else str(activity)
    line = f"{run.member_line(member)} · last screen change {shown}"
    for item in member.get("denied_paths", []):
        line += (
            f"\n  denied {item['path']} ({item['reason']}) "
            f"run {item['run']} turn {item['turn']}"
        )
    return line


def _status(
    panel_id: str, as_json: bool, env: Mapping[str, str], out: TextIO, err: TextIO
) -> None:
    """Print a complete record or summaries of readable panels oldest first."""
    if panel_id:
        panel = _load(panel_id, env)
        _progress(panel, env)
        panel["live"] = record.live(panel_id, env)
        blockers = _trust_blocks(panel, env)
        if as_json:
            if blockers:
                panel["blockers"] = blockers
            print(json.dumps(panel, indent=2), file=out)
        else:
            for key, value in panel.items():
                if key not in ("members", "left_out"):
                    shown = str(value).lower() if isinstance(value, bool) else value
                    print(f"{key}: {shown}", file=out)
            for member in panel["members"]:
                print(_status_member_line(member), file=out)
            _print_trust_blocks(blockers, err)
        return
    panels, errors = record.list_panels(env)
    for error in errors:
        print(f"emb panel: skipped {error}", file=err)
    items = []
    for panel in panels:
        _progress(panel, env)
        item = {
            key: panel[key] for key in ("id", "status", "dir", "exit", "started_at")
        }
        item.update(
            live=record.live(panel["id"], env),
            denied_paths=panel["denied_paths"],
            answered=sum(m["status"] == "answered" for m in panel["members"]),
            member_count=len(panel["members"]),
            running_members=[
                {key: m[key] for key in ("n", "seconds", "last_screen_change_at")}
                for m in panel["members"]
                if m["status"] in ("starting", "running")
            ],
        )
        if blockers := _trust_blocks(panel, env):
            item["blockers"] = blockers
        items.append(item)
        if not as_json:
            question_path = record.folder(panel["id"], env) / record.QUESTION_NAME
            try:
                question = question_path.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as error:
                question = "(question unavailable)"
                print(f"emb panel: cannot read {question_path}: {error}", file=err)
            subject = brief.subject(panel["id"], question)[:60]
            print(
                f"{item['id']}  {item['status']}  "
                f"{item['answered']}/{item['member_count']} answered  "
                f"{item['dir']}  {subject}",
                file=out,
            )
            for member in panel["members"]:
                if (
                    member["status"] in ("starting", "running")
                    or member["denied_paths"]
                ):
                    print(_status_member_line(member), file=out)
    if as_json:
        print(json.dumps(items, indent=2), file=out)


def _prepare(
    args: argparse.Namespace,
    env: Mapping[str, str],
    core_factory: run.CoreFactory,
    err: TextIO,
) -> tuple[Path, str, str, str | None, list[str], members.Selection, dict[str, Any]]:
    """Validate inputs and resolve members before allocating a panel."""
    question_path = Path(args.question_file).expanduser().absolute()
    try:
        question = question_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        raise _input_error(
            question_path, f"cannot read {question_path}: {error}"
        ) from error
    if not question.strip():
        raise CommandError(
            64, f"the question {question_path} is empty", members.HELP_LINE
        )
    top = None if args.question_only else _checkout(args.dir, question_path, env)
    read = []
    for value in args.read:
        path = Path(value).expanduser().absolute()
        if not path.exists():
            raise _input_error(path, f"path does not exist: {path}")
        read.append(str(path))
    settings = _settings(args.claim, env)
    core = core_factory(env, quiet=True)
    selection = members.select(args.member, settings, env, core.load_driver)
    _left_out(selection.left_out, err, "emb panel: ")
    if top is None:
        checkout, base = source.checkout(core, initialize=not args.dry_run)
        top = str(checkout)
    else:
        base = core._git_out(top, "rev-parse", "--verify", "HEAD^{commit}")
        if not base:
            raise CommandError(
                exits.WORKTREE_FAILED,
                f"{top} has no commit to read",
                "next: use --dir with a checkout that has a commit, "
                "or use --question-only",
            )
    run.check_trust(
        core,
        top,
        [member.entry(n) for n, member in enumerate(selection.members, 1)],
        planned=base is None,
    )
    return question_path, question, top, base, read, selection, settings


def main(
    args: argparse.Namespace,
    env: Mapping[str, str] | None,
    *,
    core_factory: run.CoreFactory = Core,
    spacing: float = run.START_SPACING,
    poll_seconds: float = run.POLL_SECONDS,
    stop: threading.Event | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Execute a panel command with injectable drivers, timing and streams."""
    out = out if out is not None else sys.stdout
    err = err if err is not None else sys.stderr
    environment = {
        key: value
        for key, value in (os.environ if env is None else env).items()
        if key not in GIT_LOCATION
    }
    stop = stop if stop is not None else threading.Event()
    panel_id = None
    mode = None
    panel = None
    question = ""
    try:
        mode = _usage(args)
        if mode == "status":
            _status(args.status, args.json, environment, out, err)
            return exits.OK
        stall = args.stall if args.stall is not None else STALL_MINUTES
        timeout = args.timeout if args.timeout is not None else TIMEOUT_MINUTES
        if mode == "question_file":
            question_path, question, top, base, read, selection, settings = _prepare(
                args, environment, core_factory, err
            )
            if args.dry_run:
                _dry_run(top, selection, args.json, out, settings["answers"])
                return exits.OK
            if shutil.which("tmux", path=environment.get("PATH", os.defpath)) is None:
                raise CommandError(69, "tmux is not on PATH", "owner: install tmux")
            panel_id = record.new_id()
            panel = record.new_panel(
                panel_id,
                dir=top,
                question_file=str(question_path),
                read=read,
                claim=args.claim,
                stall_minutes=stall,
                timeout_minutes=timeout,
                members=[m.entry(n) for n, m in enumerate(selection.members, 1)],
                left_out=selection.left_out,
                base=base,
                question_only=args.question_only,
            )
        else:
            panel_id = args.retry[0] if mode == "retry" else getattr(args, mode)
            _load(panel_id, environment, 65 if mode in ("retry", "close") else 64)
        with record.hold(panel_id, environment), stop_handlers(stop):
            if mode == "close":
                return _close_result(
                    panel_id,
                    run.close(
                        panel_id, environment, core_factory=core_factory, err=err
                    ),
                    args.json,
                    out,
                    err,
                )
            if mode == "question_file":
                assert panel is not None
                try:
                    record.create(
                        panel,
                        question,
                        brief.text(
                            panel_id, question, question_only=args.question_only
                        ),
                        environment,
                    )
                except (OSError, paths.RuntimeDirError) as error:
                    raise CommandError(
                        69, str(error), exits.line(69, "runtime") or ""
                    ) from error
            if not args.json:
                print(f"panel {panel_id}", file=out, flush=True)
            if mode == "question_file":
                outcome = run.start(
                    panel_id,
                    environment,
                    core_factory=core_factory,
                    stop=stop,
                    spacing=spacing,
                    poll_seconds=poll_seconds,
                    err=err,
                )
            elif mode == "retry":
                outcome = run.retry(
                    panel_id,
                    args.retry[1],
                    environment,
                    stall_minutes=stall,
                    timeout_minutes=timeout,
                    core_factory=core_factory,
                    stop=stop,
                    spacing=spacing,
                    poll_seconds=poll_seconds,
                    err=err,
                )
            else:
                outcome = run.recover(
                    panel_id,
                    environment,
                    stall_minutes=stall,
                    timeout_minutes=timeout,
                    core_factory=core_factory,
                    stop=stop,
                    poll_seconds=poll_seconds,
                    err=err,
                )
            return _result(outcome.panel, environment, args.json, out, err)
    except run.TrustRefused as error:
        blockers = [_trust_block(error.root, error.members)]
        retry = (
            f"emb panel --retry {panel_id} {args.retry[1]}" if mode == "retry" else None
        )
        line = _trust_action(blockers, planned=error.planned, retry=retry)
        _print_trust_blocks(blockers, err)
        print(line, file=err)
        if args.json:
            result = {
                "status": "blocked",
                "exit": exits.UNAVAILABLE,
                "dir": error.checkout,
                "blockers": blockers,
                "next": line,
            }
            if panel_id is not None:
                result["panel"] = panel_id
            print(json.dumps(result, indent=2), file=out)
        return exits.UNAVAILABLE
    except members.MemberError as error:
        _left_out(error.left_out, err, "emb panel: ")
        code, message, line = error.code, str(error), error.line
    except CommandError as error:
        code, message, line = error.code, str(error), error.line
    except RunError as error:
        code, message = error.code, str(error)
        line = (
            f"next: emb panel --status {panel_id}"
            if panel_id and error.code == exits.NOT_A_CHECKOUT
            else exits.line(error.code, error.variant, **error.context)
        )
    except record.Busy:
        code = (
            exits.REFUSED if mode in ("recover", "retry", "close") else exits.UNEXPECTED
        )
        message = f"the panel {panel_id} is still running"
        line = f"next: emb panel --status {panel_id}"
    except run.NothingToRecover as error:
        code, message = exits.REFUSED, str(error)
        line = f"next: emb panel --status {panel_id}"
    except (run.RetryRefused, run.MemberMissingError) as error:
        code = 65 if isinstance(error, run.MemberMissingError) else exits.REFUSED
        message = str(error)
        line = f"next: emb panel --status {panel_id}"
        if isinstance(error, run.RetryRefused) and panel_id:
            saved = _load(panel_id, environment)
            if saved.get("admission") in ("preparing", "stopped"):
                line = _next(
                    saved,
                    record.folder(panel_id, environment) / record.SUMMARY_NAME,
                    _trust_blocks(saved, environment),
                    environment,
                )
    except (record.LockError, paths.RuntimeDirError) as error:
        code, message, line = exits.UNAVAILABLE, str(error), exits.line(69, "runtime")
    except Exception as error:
        code, message = exits.UNEXPECTED, str(error)
        if panel_id:
            message = f"panel {panel_id}: {message}"
        line = "next: emb panel --status" + (f" {panel_id}" if panel_id else "")
    print(f"emb panel: {message}", file=err)
    print(line, file=err)
    return code
