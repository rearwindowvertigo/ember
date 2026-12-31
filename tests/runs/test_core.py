import contextlib
import hashlib
import json
import os
import shlex
import stat
import subprocess
import sys
import threading
import time
import tomllib
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from ember import choices, engines, holds, paths, processes, prune, sandbox, tmux
from ember.cli import main
from ember.engines import Driver, LaunchSpec, models, opencode2, status
from ember.engines.codex import CodexDriver, codex_home
from ember.engines.opencode import OpenCodeDriver
from ember.engines.opencode2 import DeliveryUncertainError, OpenCode2Driver
from ember.flows import command as flow_command
from ember.flows import lock as flow_lock
from ember.flows import record as flow_record
from ember.panels import record as panel_record
from ember.runs import announcements, core, exits, record, steps
from ember.runs.core import Core, RunError, StartOptions
from engines.test_opencode import Server as OpenCodeServer  # pyrefly: ignore[missing-import]
from engines.test_opencode2 import STUB_SERVER, Server  # pyrefly: ignore[missing-import]

from .stub_engine import (  # pyrefly: ignore[missing-import]
    StubDriver,
    engine_cache,
    git,
    kill_sessions,
    make_env,
    make_repo,
    script_path,
    session_folder,
)
from .test_record import _flow  # pyrefly: ignore[missing-import]


@pytest.fixture
def env(tmp_path: Path) -> Iterator[dict[str, str]]:
    environment = make_env(tmp_path)
    yield environment
    kill_sessions(tmp_path)


@pytest.fixture
def repo(tmp_path: Path, env: dict[str, str]) -> Path:
    return make_repo(tmp_path, env)


def _driver(
    env: dict[str, str],
    name: str = "claude",
    **options: Any,  # noqa: ANN401
) -> StubDriver:
    return StubDriver(name, script_path(env), **options)


def _core(
    env: dict[str, str],
    driver: Driver | None = None,
    *,
    stall: float = 0.1,
    quiet: bool = False,
    admit: Callable[[record.Run], None] | None = None,
    prepare_stop: threading.Event | None = None,
) -> Core:
    chosen = driver or _driver(env)
    return Core(
        env,
        load_driver=lambda name: chosen,
        poll_seconds=0.02,
        stall_minutes=stall,
        quiet=quiet,
        admit=admit,
        prepare_stop=prepare_stop,
    )


def _brief(tmp_path: Path, text: str, name: str = "brief.md") -> str:
    path = tmp_path / name
    path.write_text(text)
    return str(path)


def _start(
    core_: Core,
    repo: Path,
    brief: str,
    **options: Any,  # noqa: ANN401
) -> int:
    options.setdefault("engine", "claude")
    options.setdefault("window", False)
    return core_.execute(
        lambda: core_.start(StartOptions(dir=str(repo), task_file=brief, **options))
    )


def _run_id(out: str) -> str:
    first = out.splitlines()[0]
    assert first.startswith("run ")
    return first.removeprefix("run ")


def _use_cli_drivers(monkeypatch: pytest.MonkeyPatch, *drivers: StubDriver) -> None:
    by_name = {driver.name: driver for driver in drivers}
    monkeypatch.setattr(engines, "load_driver", lambda name, env: by_name[name])
    monkeypatch.setattr(core, "POLL_SECONDS", 0.02)


def _next_start(err: str) -> list[str]:
    line = next(line for line in err.splitlines() if ", then emb run " in line)
    return shlex.split(line.partition(", then emb ")[2])


def _with_arg(argv: list[str], flag: str, value: str) -> list[str]:
    result = argv.copy()
    result[result.index(flag) + 1] = value
    return result


def _fields(out: str) -> dict[str, str]:
    result = {}
    for line in out.split(core.REPLY_MARK)[0].splitlines()[1:]:
        name, _, value = line.partition(" ")
        result[name] = value
    return result


def _events(tmp_path: Path, run_id: str) -> list[dict[str, str]]:
    text = (session_folder(tmp_path, run_id) / "input.jsonl").read_text()
    return [json.loads(line) for line in text.splitlines()]


# Starting an editing run


@pytest.mark.parametrize("read_only", [False, True])
@pytest.mark.parametrize("paste", [False, True])
@pytest.mark.parametrize("source", ["file", "folder", "standing", "none"])
def test_start_lists_read_paths_in_saved_brief_and_first_message(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    read_only: bool,
    paste: bool,
    source: str,
) -> None:
    folder = tmp_path / "sources"
    nested = folder / "nested" / "notes.md"
    nested.parent.mkdir(parents=True)
    nested.write_text("Source")
    single = tmp_path / "source.md"
    single.write_text("Source")
    read: tuple[str, ...] = ()
    expected: list[Path] = []
    if source == "standing":
        choices.set_settings({"sandbox.read": [str(folder)]}, env=env)
        expected = [folder]
    elif source != "none":
        path = single if source == "file" else folder
        # CLI read paths resolve against the caller's folder, not the worktree.
        monkeypatch.chdir(tmp_path)
        read = (path.name,)
        expected = [path]
    brief = "Task\n\nRead the supplied sources.\n"
    driver = _driver(env, paste=paste)
    core_ = _core(env, driver)
    assert (
        _start(core_, repo, _brief(tmp_path, brief), read_only=read_only, read=read)
        == 0
    )
    run = record.load(core_.last_run_id or "", env)
    saved = (run.folder / record.BRIEF_NAME).read_text()
    message = core.first_message(run.id, saved, read_only=read_only)
    assert driver.commands[0][1] == message
    assert (run.folder / "turn-1.prompt.md").read_text() == message
    if paste:
        assert "".join(item.get("text", "") for item in _events(tmp_path, run.id)) == (
            message
        )
    if expected:
        assert saved.startswith(brief + "\n## Sources to read\n")
        assert [line for line in saved.splitlines() if line.startswith("- ")] == [
            f"- {path}" for path in expected
        ]
        assert str(nested) not in saved
    else:
        assert saved == brief


@pytest.mark.parametrize("route", ["panel", "preparation"])
@pytest.mark.parametrize("legacy", [False, True])
def test_start_from_saved_brief_lists_sources_once(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    route: str,
    legacy: bool,
) -> None:
    source = tmp_path / "source.md"
    source.write_text("Source")
    standing = tmp_path / "standing"
    standing.mkdir()
    choices.set_settings({"sandbox.read": [str(standing)]}, env=env)
    read = (str(source),)
    brief = "Saved task\n"
    saved = Path(_brief(tmp_path, brief, "saved-brief.md"))
    core_ = _core(env)
    if route == "preparation":
        choices.set_settings({"worktree.prepare": {str(repo): "exit 1"}}, env=env)
        assert _start(core_, repo, str(saved), read=read, read_only=True) == 79
        failed = record.load(core_.last_run_id or "", env)
        saved = failed.folder / record.BRIEF_NAME
        assert failed.start_argv[failed.start_argv.index("--task-file") + 1] == str(
            saved
        )
        choices.set_settings({"worktree.prepare": {str(repo): "true"}}, env=env)
    if legacy:
        saved.write_text(brief)
    elif route == "panel":
        saved.write_text(brief + f"\n## Sources to read\n\n- {source}\n")
    before = saved.read_bytes()
    driver = _driver(env)
    core_ = _core(env, driver)
    assert _start(
        core_, repo, str(saved), read=read, read_only=True,
        parent=record.parent("panel", "panel-saved") if route == "panel" else None,
    ) == 0  # fmt: skip
    run = record.load(core_.last_run_id or "", env)
    rendered = (run.folder / record.BRIEF_NAME).read_text()
    assert saved.read_bytes() == before
    assert rendered.count("## Sources to read") == 1
    assert f"- {source}" in rendered
    if legacy:
        assert f"- {standing}" in rendered
    else:
        assert rendered.encode() == before
    assert driver.commands[0][1] == core.first_message(
        run.id, rendered, read_only=run.read_only
    )


@pytest.mark.parametrize("name", [record.BRIEF_NAME, record.RECORD_NAME])
@pytest.mark.parametrize("read_only", [False, True])
def test_start_publishes_brief_and_record_together(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    name: str,
    read_only: bool,
) -> None:
    original = record.write_private
    written = threading.Event()
    release = threading.Event()
    brief = "Task\n\nKeep this brief unchanged.\n"
    task_file = _brief(tmp_path, brief)

    def write(path: Path, text: str) -> None:
        original(path, text)
        if path.parent.name.startswith(paths.CREATION_TMP_PREFIX) and path.name == name:
            written.set()
            assert release.wait(10)

    monkeypatch.setattr(record, "write_private", write)
    core_ = _core(env)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(_start, core_, repo, task_file, read_only=read_only)
        try:
            assert written.wait(10)
            assert record.list_runs(env) == ([], [])
            assert prune.select(0, env=env).records == {}
            result = prune.remove(0, env=env)
            assert not result.errors and not result.removed
            (temporary,) = paths.runs_dir(env).iterdir()
            assert temporary.name.startswith(paths.CREATION_TMP_PREFIX)
            assert stat.S_IMODE(temporary.stat().st_mode) == 0o700
            assert (temporary / record.BRIEF_NAME).read_text() == brief
            names = {record.BRIEF_NAME}
            if name == record.RECORD_NAME:
                names.add(record.RECORD_NAME)
                saved = (temporary / name).read_text()
                data = json.loads(saved)
                initial = record.from_json(data, record.run_dir(data["id"], env), env)
                assert saved == json.dumps(initial.to_json(), indent=2) + "\n"
                assert not initial.folder.exists()
            assert {item.name for item in temporary.iterdir()} == names
            assert all(
                stat.S_IMODE(item.stat().st_mode) == 0o600
                for item in temporary.iterdir()
            )
        finally:
            release.set()
        code = pending.result(timeout=10)
    assert code == 0, capsys.readouterr().err
    (run,), errors = record.list_runs(env)
    assert not errors and run.folder == record.run_dir(run.id, env)
    assert (run.folder / record.BRIEF_NAME).read_text() == brief
    assert list(paths.runs_dir(env).iterdir()) == [run.folder]


@pytest.mark.parametrize("name", [record.BRIEF_NAME, record.RECORD_NAME])
@pytest.mark.parametrize("error_type", [OSError, KeyboardInterrupt])
@pytest.mark.parametrize("engine", ["claude", "codex"])
def test_start_creation_failure_removes_unpublished_folder(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    name: str,
    error_type: type[BaseException],
    engine: str,
) -> None:
    original = record.write_private
    if engine == "codex":
        choices.set_settings({"sandbox.codex": "on"}, env=env)
        monkeypatch.setattr(sandbox, "require", lambda engine, env=None: None)

    def write(path: Path, text: str) -> None:
        original(path, text)
        if path.parent.name.startswith(paths.CREATION_TMP_PREFIX) and path.name == name:
            raise error_type("creation failed")

    monkeypatch.setattr(record, "write_private", write)
    driver = _driver(env, engine)
    core_ = _core(env, driver)
    code = _start(
        core_, repo, _brief(tmp_path, "Task\n"), engine=engine,
        model="gpt-5" if engine == "codex" else "opus",
    )  # fmt: skip
    assert code == (exits.INTERRUPTED if error_type is KeyboardInterrupt else 1)
    err = capsys.readouterr().err
    assert ("interrupted" if code == exits.INTERRUPTED else "creation failed") in err
    assert core_.last_run_id is None
    assert not driver.commands
    assert list(paths.runs_dir(env).iterdir()) == []
    assert record.list_runs(env) == ([], [])
    assert not paths.worktrees_dir(env).exists()
    assert not list(paths.RUN_TMP_ROOT.iterdir())


@pytest.mark.parametrize("populated", [False, True])
def test_start_refuses_existing_record_folder(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    populated: bool,
) -> None:
    ident = "claude-20260101-000000-aabbcc"
    monkeypatch.setattr(record, "new_id", lambda engine: ident)
    directory = record.make_run_dir(ident, env)
    if populated:
        (directory / record.RECORD_NAME).write_text("keep")
    driver = _driver(env)
    assert _start(_core(env, driver), repo, _brief(tmp_path, "Task\n")) == 1
    assert "already exists" in capsys.readouterr().err
    assert list(paths.runs_dir(env).iterdir()) == [directory]
    if populated:
        assert (directory / record.RECORD_NAME).read_text() == "keep"
    else:
        assert list(directory.iterdir()) == []
    assert not driver.commands


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("read_only", [False, True])
@pytest.mark.parametrize("linked", [False, True])
def test_codex_trust_refusal_precedes_launch_setup(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    dry_run: bool,
    read_only: bool,
    linked: bool,
) -> None:
    (codex_home(env) / "config.toml").unlink()
    checkout = repo
    if linked:
        checkout = tmp_path / "linked"
        git(repo, "worktree", "add", "-q", "--detach", str(checkout), env=env)
        # Trusting the source checkout does not trust a new worker worktree.
        (codex_home(env) / "config.toml").write_text(
            f'[projects.{json.dumps(str(checkout))}]\ntrust_level = "trusted"\n'
        )
    folder = checkout / "subfolder"
    folder.mkdir()
    brief = _brief(tmp_path, "Task\n")
    branches = git(repo, "branch", "--list", env=env)
    worktrees = git(repo, "worktree", "list", "--porcelain", env=env)
    before = set(tmp_path.rglob("*"))

    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("untrusted repository reached launch setup")

    monkeypatch.setattr(record, "new_id", forbidden)
    monkeypatch.setattr(sandbox, "require", forbidden)
    monkeypatch.setattr(paths, "ensure_worker_cache_dir", forbidden)
    assert _start(
        _core(env, CodexDriver(env)), folder, brief,
        engine="codex", model="gpt-5", effort="high",
        dry_run=dry_run, read_only=read_only,
    ) == 69  # fmt: skip
    out, err = capsys.readouterr()
    assert out == ""
    assert err.splitlines() == [
        f"emb run: Codex does not trust {repo}; the owner trusts it by running "
        "codex there once and choosing to trust the folder",
        f"owner: run codex in {repo} once and choose to trust the folder",
    ]
    assert "next:" not in err
    assert not paths.runs_dir(env).exists()
    assert not paths.worktrees_dir(env).exists()
    assert git(repo, "branch", "--list", env=env) == branches
    assert git(repo, "worktree", "list", "--porcelain", env=env) == worktrees
    assert set(tmp_path.rglob("*")) - before <= {
        paths.settings_db_path(env).with_suffix(".db-wal"),
        paths.settings_db_path(env).with_suffix(".db-shm"),
    }


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("read_only", [False, True])
def test_codex_repository_trust_allows_a_linked_checkout(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    dry_run: bool,
    read_only: bool,
) -> None:
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", "--detach", str(linked), env=env)
    assert _start(
        _core(env, _driver(env, "codex")), linked, _brief(tmp_path, "Task\n"),
        engine="codex", model="gpt-5", effort="high",
        dry_run=dry_run, read_only=read_only,
    ) == 0, capsys.readouterr().err  # fmt: skip


@pytest.mark.parametrize("read_only", [False, True])
def test_dry_run_resolves_team_without_creating_launch_artifacts(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    read_only: bool,
) -> None:
    choices.set_settings(
        {
            "shortlist.codex": ["gpt-6.1-sol@high"],
            "single.writer": "codex:gpt-6.1-sol",
            "single.reviewer": "codex:gpt-6.1-sol",
            "sandbox.codex": "on",
        },
        env=env,
    )
    brief = _brief(tmp_path, "Task\n")
    branches = git(repo, "branch", "--list", env=env)
    worktrees = git(repo, "worktree", "list", "--porcelain", env=env)
    before = set(tmp_path.rglob("*"))

    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("dry run reached launch setup")

    monkeypatch.setattr(paths, "run_tmp_volume", forbidden)
    monkeypatch.setattr(sandbox, "require", forbidden)
    monkeypatch.setattr(paths, "ensure_worker_cache_dir", forbidden)
    monkeypatch.setattr(record, "new_id", forbidden)
    driver = _driver(env, "codex")
    assert (
        _start(
            _core(env, driver), repo, brief,
            engine="codex", read_only=read_only, dry_run=True, window=True,
        )
        == 0
    )  # fmt: skip
    out, err = capsys.readouterr()
    role = "Reviewer" if read_only else "Writer"
    source = "single.reviewer" if read_only else "single.writer"
    assert out == (
        f"Team, Single tasks {role}: codex gpt-6.1-sol · high · standard ({source})\n"
    )
    assert err == ""
    assert driver.commands == []
    # Queries may create SQLite sidecars and the repository worktree lock.
    lock_root = paths.runtime_dir(env)
    key = hashlib.sha256(os.fsencode((repo / ".git").resolve())).hexdigest()
    created = set(tmp_path.rglob("*")) - before
    assert created <= {
        paths.settings_db_path(env).with_suffix(".db-wal"),
        paths.settings_db_path(env).with_suffix(".db-shm"),
        lock_root.parent,
        lock_root,
        lock_root / "locks",
        lock_root / "locks" / f"worktrees-{key}.lock",
    }
    assert git(repo, "branch", "--list", env=env) == branches
    assert git(repo, "worktree", "list", "--porcelain", env=env) == worktrees


def _save_catalogue(env: dict[str, str], engine: str, *entries: models.Model) -> None:
    status.save_cache_file(
        models.cache_path(engine, env),
        {
            "fetched_at": 0,
            "format_version": models.CACHE_VERSION,
            "models": [entry.to_json() for entry in entries],
            "integrations": [],
        },
        env,
    )


def _publish_claude_notice(tmp_path: Path, env: dict[str, str], output: str) -> None:
    transcript = tmp_path / "lead.jsonl"
    transcript.touch()
    session_id = env["CLAUDE_CODE_SESSION_ID"]
    tool = f"preview-{transcript.stat().st_size}"
    text = announcements.claude_notice(
        {
            "hook_event_name": "PostToolUse",
            "tool_name": "Bash",
            "transcript_path": str(transcript),
            "session_id": session_id,
            "tool_use_id": tool,
            "tool_response": {"stdout": output},
        },
        env,
    )
    assert text is not None
    with transcript.open("a") as stream:
        stream.write(json.dumps({
            "type": "attachment",
            "sessionId": session_id,
            "attachment": {
                "type": "hook_system_message",
                "hookEvent": "PostToolUse",
                "toolUseID": tool,
                "content": text,
            },
        }) + "\n")  # fmt: skip


def test_automatic_start_checks_the_posted_worker_and_brief(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    env["CLAUDECODE"] = "1"
    env["CLAUDE_CODE_SESSION_ID"] = "session"
    _save_catalogue(
        env, "codex", models.Model("gpt-6.1-sol", "Sol", ("low", "high"), "high")
    )
    choices.set_settings(
        {
            "shortlist.codex": ["gpt-6.1-sol@high", "gpt-6.1-sol-mini@high"],
            "single.writer": "auto",
            "routing.pool": {"codex:gpt-6.1-sol": {"scores": {}}},
        },
        env=env,
    )
    claim = "route-claim"
    choices.claim(claim, env=env)
    options = {
        "engine": "codex",
        "model": "gpt-6.1-sol",
        "effort": "low",
        "claim": claim,
    }
    brief = _brief(tmp_path, "Task\n")
    driver = _driver(env, "codex")
    run = _core(env, driver)
    assert _start(run, repo, brief, **options) == exits.REFUSED
    assert "no published announcement" in capsys.readouterr().err
    assert not driver.commands
    assert not paths.runs_dir(env).exists()
    assert (
        _start(run, repo, brief, dry_run=True, announce="Exact tests", **options) == 0
    )
    _publish_claude_notice(tmp_path, env, capsys.readouterr().out)
    no_session = env.copy()
    del no_session["CLAUDE_CODE_SESSION_ID"]
    for start_env in (
        dict(no_session, CLAUDE_CODE_SESSION_ID="other-session"),
        no_session,
        dict(no_session, CLAUDE_CODE_SESSION_ID=""),
    ):
        assert _start(_core(start_env, driver), repo, brief, **options) == exits.REFUSED
        assert "no published announcement" in capsys.readouterr().err
        assert not driver.commands
        assert not paths.runs_dir(start_env).exists()
    assert _start(
        run, repo, _brief(tmp_path, "Another task\n", "other.md"), **options
    ) == (exits.REFUSED)
    assert _start(run, repo, brief, **(options | {"effort": "high"})) == exits.REFUSED
    outside = options | {"model": "gpt-6.1-sol-mini"}
    assert _start(run, repo, brief, **outside) == exits.REFUSED
    assert "not an eligible Routing pool model" in capsys.readouterr().err
    assert not driver.commands
    choices.set_settings({"single.writer": "ask"}, env=env)
    assert _start(run, repo, brief, **options) == exits.REFUSED
    assert "no longer lets the lead choose" in capsys.readouterr().err
    choices.set_settings({"single.writer": "auto"}, env=env)
    assert _start(run, repo, brief, **options) == 0
    assert _start(run, repo, brief, **options) == exits.REFUSED
    assert len(driver.commands) == 1
    assert _start(run, repo, brief, owner_choice=True, **outside) == 0
    assert len(driver.commands) == 2


@pytest.mark.parametrize(
    ("catalogue", "effort", "refusal"),
    [
        ("missing", "high", "no saved effort catalogue entry"),
        ("missing", None, "no saved effort catalogue entry"),
        ("other-integration", "high", "no saved effort catalogue entry"),
        ("other-integration", None, "no saved effort catalogue entry"),
        ("efforts", "low", "does not advertise low effort"),
        ("efforts", None, "choose an effort"),
        ("efforts", "high", None),
        ("no-effort", None, None),
    ],
)
def test_automatic_opencode_effort_uses_exact_saved_catalogue(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    catalogue: str,
    effort: str | None,
    refusal: str | None,
) -> None:
    env.update(CLAUDECODE="1", CLAUDE_CODE_SESSION_ID="session")
    model = "openrouter/openai/example"
    claim = "route-claim"
    choices.set_settings(
        {
            "shortlist.opencode": [model],
            "single.writer": "auto",
            "routing.pool": {f"opencode:{model}": {"scores": {}}},
        },
        env=env,
    )
    choices.claim(claim, env=env)
    if catalogue != "missing":
        ident = "openai/example" if catalogue == "other-integration" else model
        efforts = () if catalogue == "no-effort" else ("high",)
        _save_catalogue(env, "opencode", models.Model(ident, ident, efforts))
    worker = _driver(env, "opencode")
    monkeypatch.setattr(worker, "default_effort", OpenCodeDriver(env).default_effort)
    _use_cli_drivers(monkeypatch, worker)

    def unexpected(*args: object, **kwargs: object) -> None:
        pytest.fail("automatic effort selection contacted a catalogue or wrote a cache")

    monkeypatch.setattr(models, "fetch_json", unexpected)
    monkeypatch.setattr(models, "_run_models", unexpected)
    monkeypatch.setattr(status, "save_cache_file", unexpected)
    argv = [
        "run", "--engine", "opencode", "--model", model, "--claim", claim,
        "--dir", str(repo), "--task-file", _brief(tmp_path, "Task\n"),
    ]  # fmt: skip
    if effort is not None:
        argv.extend(("--effort", effort))
    preview = [*argv, "--dry-run", "--announce", "The task only needs a small edit"]
    if refusal is None:
        assert main(preview, env=env) == exits.OK
        _publish_claude_notice(tmp_path, env, capsys.readouterr().out)
        cache = models.cache_path("opencode", env)
        saved = cache.read_bytes()
        cache.unlink()
        assert main(argv, env=env) == exits.REFUSED
        assert "emb engines --models opencode" in capsys.readouterr().err
        assert not worker.commands
        cache.write_bytes(saved)
        assert main(argv, env=env) == exits.OK
        started, _ = worker.commands[0]
        assert started.model == model
        assert started.effort == effort
        return

    for args in (preview, argv):
        assert main(args, env=env) == exits.REFUSED
        out, err = capsys.readouterr()
        assert not out
        assert model in err and refusal in err
        assert "emb engines --models opencode" in err
        assert not announcements.pending(claim, env)
        assert not worker.commands and not record.list_runs(env)[0]


@pytest.mark.parametrize("advertised", [True, False])
def test_automatic_codex_default_effort_is_resolved_offline(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    advertised: bool,
) -> None:
    choices.set_settings(
        {"single.writer": "auto", "routing.pool": {"codex:gpt-5": {"scores": {}}}},
        env=env,
    )
    choices.claim("route-claim", env=env)
    default_effort = "high" if advertised else "low"
    _save_catalogue(
        env, "codex", models.Model("gpt-5", "GPT-5", ("high",), default_effort)
    )

    def unexpected(*args: object, **kwargs: object) -> None:
        pytest.fail("an expired catalogue caused discovery or a cache write")

    monkeypatch.setattr(models, "_read_codex", unexpected)
    monkeypatch.setattr(status, "save_cache_file", unexpected)
    assert _start(
        _core(env, CodexDriver(env)), repo, _brief(tmp_path, "Task\n"),
        engine="codex", model="gpt-5", claim="route-claim", dry_run=True,
    ) == (exits.OK if advertised else exits.REFUSED)  # fmt: skip
    out, err = capsys.readouterr()
    if advertised:
        assert "codex gpt-5 · high" in out
    else:
        assert "codex:gpt-5 does not advertise low effort" in err
        assert "emb engines --models codex" in err


@pytest.mark.parametrize("connected", [False, True])
def test_dry_run_checks_engine_without_writing_a_missing_cache(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    connected: bool,
) -> None:
    engine_cache(env, {"claude": connected})
    held = status.cached(env)
    assert held is not None
    env["XDG_CACHE_HOME"] = str(tmp_path / "absent-cache")
    checked = []

    def check(engine: str, env: object) -> status.EngineStatus:
        checked.append(engine)
        return held[engine]

    monkeypatch.setattr(status, "check", check)
    assert _start(_core(env), repo, _brief(tmp_path, "Task\n"), dry_run=True) == (
        0 if connected else 69
    )
    out, err = capsys.readouterr()
    assert checked == ["claude"]
    assert not Path(env["XDG_CACHE_HOME"]).exists()
    assert not paths.runs_dir(env).exists()
    if connected:
        assert "claude opus · high" in out
        assert err == ""
    else:
        assert out == ""
        assert "claude is not connected" in err


@pytest.mark.parametrize("driver_type", [CodexDriver, OpenCodeDriver, OpenCode2Driver])
@pytest.mark.parametrize("expired_cache", [False, True])
@pytest.mark.parametrize("selection", ["saved", "default", "invalid"])
def test_dry_run_real_drivers_never_write_model_caches(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    driver_type: type[CodexDriver] | type[OpenCodeDriver],
    expired_cache: bool,
    selection: str,
) -> None:
    engine = driver_type.name
    model = "gpt-6.1-sol" if engine == "codex" else "openai/gpt-6.1-sol"
    choices.set_settings(
        {
            f"shortlist.{engine}": [f"{model}@high"],
            "single.writer": f"{engine}:{model}" if selection == "saved" else "ask",
        },
        env=env,
    )
    held = status.cached(env)
    assert held is not None
    env["XDG_CACHE_HOME"] = str(tmp_path / "model-cache")
    monkeypatch.setattr(status, "check", lambda engine, env: held[engine])
    discovered = []

    def codex_reply(argv: list[str], env: Mapping[str, str]) -> tuple[int, str, str]:
        assert argv[1:] == ["debug", "models"]
        discovered.append("codex")
        return 0, json.dumps({"models": [{
            "slug": model,
            "visibility": "list",
            "supported_reasoning_levels": [{"effort": "high"}, {"effort": "xhigh"}],
            "default_reasoning_level": "high",
        }]}), ""  # fmt: skip

    def unexpected_fetch(url: str, timeout: float) -> object:
        pytest.fail("OpenCode default effort does not discover models")

    monkeypatch.setattr(status, "locate", lambda engine, env: f"/mock/{engine}")
    monkeypatch.setattr(models, "_run_models", codex_reply)
    monkeypatch.setattr(models, "fetch_json", unexpected_fetch)
    cache = models.cache_path(engine, env)
    if expired_cache:
        status.save_cache_file(
            cache,
            {
                "fetched_at": 0,
                "models": [models.Model(model, model, ("low",), "low").to_json()],
            },
            env,
        )
    before = (cache.read_bytes(), cache.stat().st_mtime_ns) if expired_cache else None

    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("dry run attempted a cache write")

    monkeypatch.setattr(status, "save_cache_file", forbidden)
    options: dict[str, object] = {} if selection == "saved" else {"model": model}
    if selection == "invalid":
        options["effort"] = "low" if engine == "codex" else "High"
    code = _start(
        _core(env, driver_type(env)), repo, _brief(tmp_path, "Task\n"),
        engine=engine, dry_run=True, **options,
    )  # fmt: skip
    out, err = capsys.readouterr()
    if selection == "invalid":
        assert code == 64
        assert out == ""
        assert "does not take the effort" in err
    else:
        assert code == 0, err
        effort = (
            "default" if engine == "opencode" and selection == "default" else "high"
        )
        assert f"{engine} {model} · {effort}" in out
        assert err == ""
    assert bool(discovered) == (engine == "codex")
    if before is None:
        assert not Path(env["XDG_CACHE_HOME"]).exists()
    else:
        assert (cache.read_bytes(), cache.stat().st_mtime_ns) == before
        assert set(cache.parent.iterdir()) == {cache}
    assert not paths.runs_dir(env).exists()
    assert not paths.worktrees_dir(env).exists()


def test_start_announces_resolved_worker_before_driver_command(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    expected = (
        "Team, Single tasks Writer: claude opus · low "
        "(model: single.writer, effort: --effort)\n"
    )
    brief = _brief(tmp_path, "Task\n")
    assert _start(_core(env), repo, brief, effort="low", dry_run=True) == 0
    assert capsys.readouterr().out == expected
    driver = _driver(env)
    command = driver.command
    observed = []

    def observe(run: record.Run, message: str) -> LaunchSpec:
        out, err = capsys.readouterr()
        assert out == f"run {run.id}\n"
        assert err.startswith(expected)
        observed.append(run.id)
        return command(run, message)

    monkeypatch.setattr(driver, "command", observe)
    assert _start(_core(env, driver, quiet=True), repo, brief, effort="low") == 0
    assert len(observed) == 1


@pytest.mark.parametrize("default", [None, "medium"])
@pytest.mark.parametrize("explicit", [False, True])
def test_dry_run_reports_driver_default_and_ignores_subagent_row(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    default: str | None,
    explicit: bool,
) -> None:
    engine = "claude" if explicit else "opencode"
    model = "opus" if explicit else "openrouter/model"
    choices.set_settings(
        {
            "shortlist.opencode": ["openrouter/model"],
            "single.writer": f"{engine}:{model}",
            "single.writer_as": "subagent" if explicit else "cli",
        },
        env=env,
    )
    driver = _driver(env, engine)
    monkeypatch.setattr(driver, "default_effort", lambda model: default)
    brief = _brief(tmp_path, "Task\n")
    options = {"model": model} if explicit else {}
    assert (
        _start(
            _core(env, driver), repo, brief,
            engine=engine, dry_run=True, as_json=True, **options,
        )
        == 0
    )  # fmt: skip
    out, err = capsys.readouterr()
    source = "--model" if explicit else "single.writer"
    data = json.loads(out)
    assert (data["model_source"], data["effort_source"]) == (source, source)
    assert data["effort"] == default
    assert data["speed"] is None
    assert err == ""
    assert (
        _start(_core(env, driver), repo, brief, engine=engine, dry_run=True, **options)
        == 0
    )
    assert capsys.readouterr().out == (
        f"Team, Single tasks Writer: {engine} {model} · "
        f"{default or 'default'} ({source})\n"
    )


@pytest.mark.parametrize("read_only", [False, True])
def test_start_from_linked_checkout_records_main_and_common(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    read_only: bool,
) -> None:
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", "-b", "linked", str(linked), env=env)
    assert (
        _start(
            _core(env),
            linked,
            _brief(tmp_path, "Review\n@reply fine\n"),
            read_only=read_only,
        )
        == 0
    )
    run = record.load(_run_id(capsys.readouterr().out), env)
    assert run.repo == str(linked)
    assert run.main == str(repo)
    assert run.common == str(repo / ".git")


def test_editing_run_commits_its_turn(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    brief = _brief(
        tmp_path, "Add a greeting\n\n@write hello.txt hi there\n@reply all done\n"
    )
    driver = _driver(env)
    code = _start(
        _core(env, driver), repo, brief, trailers=("Co-Authored-By: X <x@y>",)
    )
    out, err = capsys.readouterr()
    assert code == 0, err
    run_id = _run_id(out)
    assert run_id.startswith("claude-")
    lines = out.splitlines()
    assert lines[1].startswith("claude opus · high · ")
    assert lines[1].endswith(" · exit 0 · 1 files · turn 1")
    run = record.load(run_id, env)
    worktree = paths.worktree_path(run_id, env)
    fields = _fields(out)
    assert fields["run"] == run_id
    assert fields["worktree"] == str(worktree)
    assert fields["branch"] == f"ember/claude/{run_id}"
    assert fields["commit"] == run.commits[0]
    assert fields["window"] == "-"
    assert fields["reply"] == str(run.folder / "turn-1.md")
    assert out.split(core.REPLY_MARK + "\n")[1] == "all done\n"
    assert run.status == record.WAITING
    assert run.turn == 1
    assert run.turn_state == record.COMMITTED
    assert run.repo == str(repo)
    assert run.main == str(repo)
    assert run.common == str(repo / ".git")
    assert run.worktree == str(worktree)
    assert run.base == git(repo, "rev-parse", "HEAD", env=env)
    assert run.base_branch == git(repo, "branch", "--show-current", env=env)
    assert run.expected_head == run.commits[0]
    assert run.sandbox == "none"
    assert run.network is False
    assert run.read_effective == ()
    assert run.subject == "Add a greeting"
    assert run.last_exit == 0
    assert (worktree / "hello.txt").read_text() == "hi there\n"
    message = git(worktree, "log", "-1", "--format=%B", env=env)
    assert message == "Add a greeting\n\nCo-Authored-By: X <x@y>"
    assert git(worktree, "rev-parse", "--abbrev-ref", "HEAD", env=env) == run.branch
    assert git(repo, "status", "--porcelain", env=env) == ""
    assert not (repo / ".ember").exists()
    common = Path(git(repo, "rev-parse", "--git-common-dir", env=env))
    exclude = repo / common / "info" / "exclude"
    assert not exclude.exists() or ".ember/" not in exclude.read_text()
    assert stat.S_IMODE(paths.worktrees_dir(env).stat().st_mode) == 0o700
    assert (run.folder / "brief.md").read_text() == Path(brief).read_text()
    assert (run.folder / "turn-1.md").read_text() == "all done"
    assert stat.S_IMODE(run.folder.stat().st_mode) == 0o700
    assert stat.S_IMODE((run.folder / "run.json").stat().st_mode) == 0o600
    pasted = "".join(item.get("text", "") for item in _events(tmp_path, run_id))
    assert pasted == core.first_message(
        run_id, Path(brief).read_text(), read_only=False
    )
    assert pasted.startswith(
        f"Brief from the lead for Ember run {run_id}.\n\n"
        "You may run git commands that only read"
    )
    assert driver.commands[0][1] == pasted


def test_turn_without_changes_makes_no_commit(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = _start(_core(env), repo, _brief(tmp_path, "Look around\n"))
    out, _ = capsys.readouterr()
    assert code == 0
    assert " · exit 0 · 0 files · turn 1" in out
    run = record.load(_run_id(out), env)
    assert run.commits == ()
    assert run.turn_state == record.COMMITTED
    assert _fields(out)["commit"] == "-"


def test_quiet_prints_first_line_and_summary(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = _start(_core(env, quiet=True), repo, _brief(tmp_path, "Task\n"))
    out, _ = capsys.readouterr()
    assert code == 0
    lines = out.splitlines()
    assert len(lines) == 2
    assert lines[0].startswith("run claude-")
    assert lines[1].endswith("turn 1")


def test_long_subject_is_cut_and_later_turns_are_numbered(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    subject = "x" * 80
    brief = _brief(tmp_path, f"\n{subject}\n@write a.txt one\n")
    code = _start(_core(env), repo, brief)
    out, _ = capsys.readouterr()
    assert code == 0
    run_id = _run_id(out)
    run = record.load(run_id, env)
    log = git(Path(run.worktree), "log", "-1", "--format=%s", env=env)
    assert log == "x" * 72
    message = _brief(tmp_path, "@write b.txt two\n", "message.md")
    code = _core(env).execute(lambda: _core(env).send(run_id, message))
    out, err = capsys.readouterr()
    assert code == 0, err
    assert out.splitlines()[0].endswith(" · exit 0 · 1 files · turn 2")
    log = git(Path(run.worktree), "log", "-1", "--format=%s", env=env)
    assert log == "x" * 72 + " (turn 2)"
    run = record.load(run_id, env)
    assert len(run.commits) == 2
    assert run.turn == 2
    assert run.reply == str(run.folder / "turn-2.md")
    # The message goes in as written, with no line above it.
    texts = [item["text"] for item in _events(tmp_path, run_id) if "text" in item]
    assert texts[-1] == "@write b.txt two\n"


def test_effort_from_driver_when_menu_row_names_another_model(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = _start(_core(env), repo, _brief(tmp_path, "Task\n"), model="sonnet")
    out, _ = capsys.readouterr()
    assert code == 0
    run = record.load(_run_id(out), env)
    assert (run.model, run.effort) == ("sonnet", "medium")


def test_explicit_effort_wins(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = _start(_core(env), repo, _brief(tmp_path, "Task\n"), effort="low")
    out, _ = capsys.readouterr()
    assert code == 0
    run = record.load(_run_id(out), env)
    assert (run.model, run.effort) == ("opus", "low")


def test_brief_on_the_command_line_is_not_pasted(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    driver = _driver(env, paste=False)
    code = _start(_core(env, driver), repo, _brief(tmp_path, "Task\n@write c.txt c\n"))
    out, err = capsys.readouterr()
    assert code == 0, err
    run_id = _run_id(out)
    assert _events(tmp_path, run_id) == []
    assert " · 1 files · turn 1" in out


def test_window_opens_with_terminal_setting(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    choices.set_settings({"terminal": "true"}, env=env)
    code = _start(_core(env), repo, _brief(tmp_path, "Task\n"), window=True)
    out, _ = capsys.readouterr()
    assert code == 0
    assert _fields(out)["window"].isdigit()


def test_failed_window_warns_and_run_continues(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    choices.set_settings({"terminal": str(tmp_path / "no-terminal")}, env=env)
    code = _start(_core(env), repo, _brief(tmp_path, "Task\n"), window=True)
    out, err = capsys.readouterr()
    assert code == 0
    assert "WARNING: no window for claude-" in err
    assert _fields(out)["window"] == "-"


# Read-only runs


def test_read_only_run_works_in_a_detached_worktree(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (repo / "dirty.txt").write_text("before\n")
    code = _start(
        _core(env), repo, _brief(tmp_path, "Review\n@reply fine\n"), read_only=True
    )
    out, err = capsys.readouterr()
    assert code == 0, err
    run = record.load(_run_id(out), env)
    assert run.read_only
    assert run.worktree == str(paths.worktree_path(run.id, env))
    assert run.detached
    assert not (Path(run.worktree) / "dirty.txt").exists()
    assert (
        git(Path(run.worktree), "rev-parse", "--abbrev-ref", "HEAD", env=env) == "HEAD"
    )
    assert run.branch is None
    assert run.expected_head is None
    assert run.commits == ()
    assert run.turn_state == record.COLLECTED
    assert run.last_reason is None
    short_base = git(Path(run.worktree), "rev-parse", "--short", "HEAD", env=env)
    assert (
        f"WARNING: read-only run {run.id} does not see uncommitted dirty.txt "
        f"(reads {short_base})\n" in err
    )
    assert f"read-only run {run.id} changed" not in err
    assert not (repo / ".ember").exists()
    assert _fields(out)["branch"] == "-"


@pytest.mark.parametrize("saved_base", [False, True])
def test_read_only_warning_names_the_commit_used_when_source_head_moves(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    saved_base: bool,
) -> None:
    """Keep the warning and detached worktree on the same resolved commit."""
    base = git(repo, "rev-parse", "HEAD", env=env)
    git(repo, "config", "core.abbrev", "12", env=env)
    short_base = git(repo, "rev-parse", "--short", base, env=env)
    if saved_base:
        git(repo, "commit", "--allow-empty", "-m", "Later commit", env=env)
    (repo / "dirty.txt").write_text("Owner notes\n")
    core_ = _core(env)
    create_worktree = core_._create_worktree

    def move_head_then_create(run: record.Run, main: Path) -> None:
        """Move the source HEAD between the warning and worktree creation."""
        git(repo, "commit", "--allow-empty", "-m", "Moved before launch", env=env)
        create_worktree(run, main)

    monkeypatch.setattr(core_, "_create_worktree", move_head_then_create)
    assert _start(
        core_, repo, _brief(tmp_path, "Review\n@reply fine\n"),
        read_only=True, base=base if saved_base else None,
    ) == 0  # fmt: skip
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    assert run.base == base
    assert git(repo, "rev-parse", "HEAD", env=env) != base
    assert git(Path(run.worktree), "rev-parse", "HEAD", env=env) == base
    assert (
        f"WARNING: read-only run {run.id} does not see uncommitted dirty.txt "
        f"(reads {short_base})\n"
    ) in err
    assert "WARNING:" not in out


@pytest.mark.parametrize("short_base", [None, ""])
def test_read_only_start_without_short_hash_uses_resolved_commit(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    short_base: str | None,
) -> None:
    """A missing short hash uses the resolved commit and lets the run finish."""
    base = git(repo, "rev-parse", "HEAD", env=env)
    (repo / "dirty.txt").write_text("Owner notes\n")
    core_ = _core(env)
    git_out = core_._git_out

    def without_short_hash(cwd: str | Path, *args: str) -> str | None:
        """Return no hash only for the warning's abbreviation lookup."""
        if args == ("rev-parse", "--short", base):
            return short_base
        return git_out(cwd, *args)

    monkeypatch.setattr(core_, "_git_out", without_short_hash)
    assert (
        _start(core_, repo, _brief(tmp_path, "Review\n@reply fine\n"), read_only=True)
        == 0
    )
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    assert run.base == base
    assert run.turn_state == record.COLLECTED
    assert run.last_exit == 0
    assert (
        f"WARNING: read-only run {run.id} does not see uncommitted dirty.txt "
        f"(reads {base[:12]})\n"
    ) in err


def test_read_only_run_that_changes_files_is_reported(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    brief = _brief(tmp_path, "Review\n@write README.md changed\n@write new.txt n\n")
    core_ = _core(env)
    code = _start(core_, repo, brief, read_only=True)
    out, err = capsys.readouterr()
    assert code == 0
    run = record.load(_run_id(out), env)
    assert f"WARNING: read-only run {run.id} changed {run.worktree}/README.md\n" in err
    assert f"WARNING: read-only run {run.id} changed {run.worktree}/new.txt\n" in err
    assert (
        run.last_reason == f"changed {run.worktree}/README.md, {run.worktree}/new.txt"
    )
    assert (repo / "README.md").read_text() == "hello\n"
    assert git(repo, "log", "--format=%s", env=env) == "first"
    assert run.branch is None and run.commits == ()
    assert core_.close(run.id) == 0
    assert Path(run.worktree, "README.md").read_text() == "changed\n"
    assert Path(run.worktree, "new.txt").read_text() == "n\n"
    assert f"git worktree remove --force {run.worktree}" in capsys.readouterr().err


def test_read_only_run_can_build_ignored_files_without_changes_or_commits(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (repo / ".gitignore").write_text(".venv/\nbuild/\n")
    git(repo, "add", ".gitignore", env=env)
    git(repo, "commit", "-q", "-m", "build ignores", env=env)
    base = git(repo, "rev-parse", "HEAD", env=env)
    core_ = _core(env)
    brief = _brief(
        tmp_path, "Review\n@write .venv/pyvenv.cfg test\n@write build/result test\n"
    )
    assert _start(core_, repo, brief, read_only=True) == 0
    out, err = capsys.readouterr()
    saved = record.load(_run_id(out), env)
    assert saved.read_only and saved.detached
    assert saved.branch is None and saved.commits == ()
    assert saved.turn_state == record.COLLECTED and saved.last_reason is None
    assert git(Path(saved.worktree), "rev-parse", "HEAD", env=env) == base
    assert git(repo, "rev-parse", "HEAD", env=env) == base
    assert Path(saved.worktree, ".venv/pyvenv.cfg").read_text() == "test\n"
    assert not (repo / ".venv").exists() and not (repo / "build").exists()
    assert f"read-only run {saved.id} changed" not in err
    assert core_.close(saved.id) == 0
    assert not Path(saved.worktree).exists()
    assert not capsys.readouterr().err


# Turn failures


def test_stall_leaves_the_session_running_and_recover_collects(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    brief = _brief(tmp_path, "Slow\n@hang\n@write late.txt late\n@reply late\n")
    code = _start(_core(env, stall=0.01), repo, brief)
    out, err = capsys.readouterr()
    assert code == 124
    run_id = _run_id(out)
    assert "did not change for 0.01 min" in err
    assert err.splitlines()[-1] == (
        f"next: emb run --recover {run_id} "
        "(waits for the turn still running in its session, then collects it)"
    )
    run = record.load(run_id, env)
    assert run.status == record.RUNNING
    assert run.turn_state == record.SENT
    assert run.last_exit == 124
    unfinished = record.load_outcome(run, 1)
    assert unfinished["exit"] is None
    assert unfinished["state"] is None
    assert unfinished["seconds"] > 0
    (run.folder / "stub" / "release").write_text("")
    code = _core(env).execute(lambda: _core(env).recover(run_id))
    out, err = capsys.readouterr()
    assert code == 0, err
    assert " · 1 files · turn 1" in out
    run = record.load(run_id, env)
    assert run.status == record.WAITING
    assert run.turn_state == record.COMMITTED
    assert len(run.commits) == 1
    completed = record.load_outcome(run, 1)
    assert completed["exit"] == 0
    assert completed["seconds"] >= unfinished["seconds"]


def test_screen_changes_keep_a_turn_waiting(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    brief = _brief(tmp_path, "Busy\n@sleep 1.5\n")
    code = _start(_core(env, stall=0.01), repo, brief)
    _, err = capsys.readouterr()
    assert code == 0, err


@pytest.mark.parametrize(
    ("line", "code", "state", "reason"),
    [
        ("@provider rate limited", 73, record.FAILED, "provider error"),
        ("@fail model crashed", 71, record.FAILED, "engine failure"),
        ("@empty", 80, record.WAITING, "no reply"),
    ],
)
def test_turn_outcomes(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    line: str,
    code: int,
    state: str,
    reason: str,
) -> None:
    brief = _brief(tmp_path, f"Task\n@write work.txt w\n{line}\n")
    result = _start(_core(env), repo, brief)
    out, err = capsys.readouterr()
    assert result == code
    run = record.load(_run_id(out), env)
    assert run.status == state
    assert run.last_exit == code
    outcome = record.load_outcome(run, 1)
    assert outcome["exit"] == code
    assert outcome["seconds"] >= 0
    assert outcome["incomplete"] == reason
    assert f" · exit {code} · 1 files · turn 1" in out
    assert len(run.commits) == 1
    assert err.splitlines()[-1] == exits.line(code, run=run.id)
    subject = git(Path(run.worktree), "log", "-1", "--format=%s", env=env)
    assert subject == f"Task (turn 1, incomplete: {reason})"


def test_incomplete_later_turn_and_long_subject(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run_id = _started(tmp_path, env, repo, capsys, text="y" * 80 + "\n")
    message = _brief(tmp_path, "@write m.txt m\n@fail broke\n", "m.md")
    core_ = _core(env)
    assert core_.execute(lambda: core_.send(run_id, message)) == 71
    run = record.load(run_id, env)
    subject = git(Path(run.worktree), "log", "-1", "--format=%s", env=env)
    assert subject == "y" * 72 + " (turn 2, incomplete: engine failure)"


@pytest.mark.parametrize("legacy", [False, True])
def test_recover_commits_a_collected_failed_turn_with_its_reason(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    legacy: bool,
) -> None:
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    brief = _brief(tmp_path, "Task\n@write p.txt p\n@provider rate limited\n")
    code = _start(_core(env), repo, brief)
    out, err = capsys.readouterr()
    assert code == 73
    assert "also exit 77" in err
    run_id = _run_id(out)
    run = record.load(run_id, env)
    assert run.turn_state == record.COLLECTED
    assert run.commits == ()
    saved = record.load_outcome(run, 1)
    assert saved["exit"] == 73
    if legacy:
        del saved["exit"]
        del saved["seconds"]
        record.outcome_path(run, 1).write_text(json.dumps(saved))
    hook.unlink()
    core_ = _core(env)
    assert core_.execute(lambda: core_.recover(run_id)) == 73
    run = record.load(run_id, env)
    assert run.turn_state == record.COMMITTED
    subject = git(Path(run.worktree), "log", "-1", "--format=%s", env=env)
    assert subject == "Task (turn 1, incomplete: provider error)"
    result = record.load_outcome(run, 1)
    assert result["exit"] == 73
    assert result["provider_error"] is True
    assert result["seconds"] >= saved.get("seconds", 0)


def test_signed_out_turn_refreshes_status_and_exits_69(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bin_dir = Path(env["PATH"].split(":")[0])
    for name in ("claude", "codex", "opencode"):
        (bin_dir / name).write_text("#!/bin/sh\nexit 1\n")
        (bin_dir / name).chmod(0o755)
    code = _start(
        _core(env),
        repo,
        _brief(tmp_path, "Task\n@write s.txt s\n@signedout not logged in\n"),
    )
    out, err = capsys.readouterr()
    assert code == 69
    assert "emb run: not logged in" in err
    worktree = Path(record.load(_run_id(out), env).worktree)
    subject = git(worktree, "log", "-1", "--format=%s", env=env)
    assert subject == "Task (turn 1, incomplete: sign-in failure)"
    held = json.loads(Path(env["XDG_CACHE_HOME"], "ember", "engines.json").read_text())
    assert held["engines"]["claude"]["checked_at"] != 1.0
    assert err.splitlines()[-1].startswith("owner: ")
    assert record.load(_run_id(out), env).status == record.FAILED


def test_engine_that_exits_mid_turn_is_71(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    brief = _brief(tmp_path, "Task\n@write e.txt e\n@exit\n")
    code = _start(_core(env), repo, brief)
    out, err = capsys.readouterr()
    assert code == 71
    assert "exited before the turn ended" in err
    run = record.load(_run_id(out), env)
    assert run.status == record.FAILED
    assert run.ended_at is not None
    assert run.turn_state == record.COMMITTED
    subject = git(Path(run.worktree), "log", "-1", "--format=%s", env=env)
    assert subject == "Task (turn 1, incomplete: engine failure)"


def test_read_only_failed_turn_commits_nothing(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    brief = _brief(tmp_path, "Review\n@write r.txt r\n@fail broke\n")
    assert _start(_core(env), repo, brief, read_only=True) == 71
    assert git(repo, "log", "--format=%s", env=env) == "first"


def test_moved_head_is_76(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    brief = _brief(
        tmp_path,
        "Task\n@write x.txt x\n@git commit -q --allow-empty -m own\n",
    )
    code = _start(_core(env), repo, brief)
    out, err = capsys.readouterr()
    assert code == 76
    run = record.load(_run_id(out), env)
    assert "nothing committed" in err
    assert err.splitlines()[-1].startswith(f"next: git -C {run.worktree} log")
    assert run.commits == ()
    assert run.status == record.WAITING
    assert run.turn_state == record.COLLECTED


def test_hook_refusal_is_77(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\necho refused by hook >&2\nexit 1\n")
    hook.chmod(0o755)
    code = _start(_core(env), repo, _brief(tmp_path, "Task\n@write y.txt y\n"))
    out, err = capsys.readouterr()
    assert code == 77
    assert "refused by hook" in err
    run = record.load(_run_id(out), env)
    assert run.commits == ()
    assert run.last_exit == 77
    assert (run.folder / core.HOOK_REFUSAL_NAME).read_text() == "refused by hook\n"
    assert err.splitlines()[-1].startswith(f"next: emb run --send {run.id}")


@pytest.mark.parametrize("retry_succeeds", [False, True])
@pytest.mark.parametrize("provider_error", [False, True])
def test_send_after_hook_refusal_commits_the_fixed_files(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    retry_succeeds: bool,
    provider_error: bool,
) -> None:
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nprintf 'first stdout\\n'\nexit 1\n")
    hook.chmod(0o755)
    driver = _driver(env)
    core_ = _core(env, driver)
    failure = "@provider rate limited\n" if provider_error else ""
    assert _start(
        core_, repo, _brief(tmp_path, f"Task\n@write y.txt y\n{failure}")
    ) == (73 if provider_error else 77)
    run_id = _run_id(capsys.readouterr().out)
    run = record.load(run_id, env)
    previous_seconds = record.load_outcome(run, 1)["seconds"]
    refusal = run.folder / core.HOOK_REFUSAL_NAME
    assert refusal.read_text() == "first stdout\n"
    assert stat.S_IMODE(refusal.stat().st_mode) == 0o600
    if retry_succeeds:
        hook.unlink()
    else:
        hook.write_text(
            "#!/bin/sh\n"
            'if [ "$(git show :y.txt)" = fixed ]; then exit 0; fi\n'
            "printf 'refreshed stdout\\n'\n"
            "printf 'refreshed stderr\\377\\n' >&2\nexit 1\n"
        )

    def delivered(run: record.Run) -> None:
        assert run.turn == 2
        assert not refusal.exists()

    driver.on_wait = delivered
    correction = "@write y.txt fixed\n@write next.txt next\n"
    message = _brief(tmp_path, correction, "correction.md")
    assert core_.execute(lambda: core_.send(run_id, message)) == 0
    run = record.load(run_id, env)
    sent = [event["text"] for event in _events(tmp_path, run_id) if "text" in event][-1]
    if retry_succeeds:
        assert sent == correction
        assert len(run.commits) == 2
    else:
        assert sent == (
            "The commit hook refused your last turn's commit:\n\n"
            "```\nrefreshed stdout\nrefreshed stderr\ufffd\n```\n\n" + correction
        )
        assert len(run.commits) == 1
        assert git(Path(run.worktree), "show", "--format=", "--name-only", env=env) == (
            "next.txt\ny.txt"
        )
    assert run.turn_state == record.COMMITTED
    first = record.load_outcome(run, 1)
    assert first["exit"] == (73 if provider_error else (0 if retry_succeeds else 77))
    assert first["provider_error"] is provider_error
    assert first["seconds"] >= previous_seconds
    assert not refusal.exists()
    assert (
        git(Path(run.worktree), "log", "-1", "--format=%s", env=env) == "Task (turn 2)"
    )


@pytest.mark.parametrize("has_refusal", [False, True])
def test_send_stops_on_git_add_failure(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    has_refusal: bool,
) -> None:
    if has_refusal:
        hook = repo / ".git" / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\necho hook refused\nexit 1\n")
        hook.chmod(0o755)
    core_ = _core(env)
    real_git = core_._git

    def fail_add(cwd: str | Path, *args: str) -> subprocess.CompletedProcess[str]:
        if args[0] == "add":
            return subprocess.CompletedProcess(args, 1, "", "cannot stage files")
        return real_git(cwd, *args)

    if not has_refusal:
        monkeypatch.setattr(core_, "_git", fail_add)
    assert _start(core_, repo, _brief(tmp_path, "Task\n@write y.txt y\n")) == 77
    run_id = _run_id(capsys.readouterr().out)
    monkeypatch.setattr(core_, "_git", fail_add)
    before = _events(tmp_path, run_id)
    message = _brief(tmp_path, "Fix the files", "correction.md")
    assert core_.execute(lambda: core_.send(run_id, message)) == 77
    err = capsys.readouterr().err
    assert "git add failed" in err
    assert err.splitlines()[-1].startswith(f"next: emb run --recover {run_id}")
    run = record.load(run_id, env)
    assert run.turn == 1
    assert run.turn_state == record.COLLECTED
    assert (run.folder / core.HOOK_REFUSAL_NAME).exists() == has_refusal
    assert _events(tmp_path, run_id) == before


def test_ctrl_c_while_waiting_is_74_and_turn_keeps_running(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def stop(run: record.Run) -> None:
        raise KeyboardInterrupt

    driver = _driver(env, on_wait=stop)
    code = _start(_core(env, driver), repo, _brief(tmp_path, "Task\n@hang\n"))
    out, err = capsys.readouterr()
    assert code == 74
    run_id = _run_id(out)
    assert err.splitlines()[-1].startswith(f"next: emb run --recover {run_id}")
    run = record.load(run_id, env)
    assert run.status == record.RUNNING
    assert run.last_exit == 74


def test_ctrl_c_while_committing_is_74_and_recover_finishes(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def stop(run: record.Run) -> object:
        raise KeyboardInterrupt

    core_ = _core(env)
    monkeypatch.setattr(core_, "_commit", stop)
    code = _start(core_, repo, _brief(tmp_path, "Task\n@write k.txt k\n"))
    out, err = capsys.readouterr()
    assert code == 74
    run_id = _run_id(out)
    assert err.splitlines()[-1] == (
        f"next: emb run --recover {run_id} (finishes the saved turn)"
    )
    run = record.load(run_id, env)
    assert run.turn_state == record.COLLECTED
    assert run.last_exit == 74
    assert _core(env).execute(lambda: _core(env).recover(run_id)) == 0
    run = record.load(run_id, env)
    assert run.turn_state == record.COMMITTED
    assert len(run.commits) == 1


def test_recovery_accumulates_seconds_for_one_result(
    tmp_path: Path,
    env: dict[str, str],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _bare_run(env, tmp_path, "claude", "none")
    run = replace(
        run,
        folder=record.make_run_dir(run.id, env),
        turn=1,
        turn_state=record.SENT,
        status=record.RUNNING,
    )
    record.save(run)
    clock = [10.0]
    monkeypatch.setattr(core.time, "monotonic", lambda: clock[0])
    core_ = _core(env)

    def ended(run: record.Run, driver: Driver) -> engines.TurnOutcome:
        clock[0] = 13.0
        return engines.TurnOutcome(engines.DONE, reply="done")

    def interrupted(run: record.Run) -> object:
        saved = record.load_outcome(run, run.turn)
        assert saved["exit"] is None
        assert saved["seconds"] == 3.0
        clock[0] = 15.0
        raise KeyboardInterrupt

    monkeypatch.setattr(core_, "_wait_turn", ended)
    monkeypatch.setattr(core_, "_commit", interrupted)
    assert core_.execute(lambda: core_._turn(run, _driver(env), 10.0, None)) == 74
    saved = record.load_outcome(run, 1)
    assert saved["exit"] is None
    assert saved["seconds"] == 5.0
    assert saved["state"] == engines.DONE

    def committed(
        run: record.Run,
    ) -> tuple[record.Run, None, int, int, None, None]:
        clock[0] = 24.0
        run = record.update(run, {"turn_state": record.COMMITTED})
        return run, None, 0, 0, None, None

    clock[0] = 20.0
    monkeypatch.setattr(core_, "_commit", committed)
    assert core_.execute(lambda: core_.recover(run.id)) == 0
    turns, errors = record.turn_results(run)
    assert not errors
    assert turns == [{"turn": 1, **saved, "exit": 0, "seconds": 9.0}]
    assert " · 9s · exit 0" in capsys.readouterr().out
    assert stat.S_IMODE(record.outcome_path(run, 1).stat().st_mode) == 0o600


def test_turn_lock_releases_with_a_duplicate_descriptor(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    original = paths.open_private_file
    duplicates: list[int] = []

    def duplicate(path: Path, flags: int = os.O_RDWR) -> int:
        fd = original(path, flags)
        if not duplicates:
            duplicates.append(os.dup(fd))
        return fd

    monkeypatch.setattr(paths, "open_private_file", duplicate)
    core_ = _core(env)
    try:
        with (
            core_._turn_lock("claude-test-000000"),
            pytest.raises(RunError, match="another emb run command"),
            core_._turn_lock("claude-test-000000"),
        ):
            pytest.fail("the turn lock was not held")
        with core_._turn_lock("claude-test-000000"):
            pass
    finally:
        for fd in duplicates:
            os.close(fd)


@pytest.mark.parametrize("operation", ["start", "add", "remove"])
def test_worktree_operations_wait_for_other_registrations(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
) -> None:
    core_ = _core(env)
    common = repo / ".git"
    saved = replace(
        _bare_run(env, tmp_path, "claude", "none"),
        common=str(common),
        worktree=str(paths.worktree_path("worker", env)),
        read_only=True,
        detached=True,
        base=git(repo, "rev-parse", "HEAD", env=env),
        status=record.CLOSED,
        folder=record.make_run_dir("claude-20260101-000000-abcdef", env),
    )
    record.save(saved)
    waiting = threading.Event()
    entered = threading.Event()
    flock = core.fcntl.flock
    run_git = core_._git

    def observe_lock(fd: int, flags: int) -> None:
        if flags == core.fcntl.LOCK_EX:
            waiting.set()
        flock(fd, flags)

    def observe_git(
        directory: str | Path, *args: str
    ) -> subprocess.CompletedProcess[str]:
        if args[0] == "worktree":
            entered.set()
        return run_git(directory, *args)

    def remove(run: record.Run) -> bool:
        entered.set()
        return True

    def work() -> None:
        if operation == "start":
            core_.start(
                StartOptions("claude", dir=str(repo), task_file=brief, window=False)
            )
        elif operation == "add":
            core_._create_worktree(saved, repo)
        else:
            core_._remove_detached(saved)

    brief = _brief(tmp_path, "Task\n")
    monkeypatch.setattr(core_, "_git", observe_git)
    monkeypatch.setattr(core.worktrees, "remove_detached", remove)
    with ThreadPoolExecutor(max_workers=1) as executor:
        with core_._worktree_lock(common):
            monkeypatch.setattr(core.fcntl, "flock", observe_lock)
            future = executor.submit(work)
            assert waiting.wait(20), "the operation did not wait for registration"
            assert not entered.is_set(), "the operation saw an unfinished registration"
        future.result(20)
    assert entered.is_set()


@pytest.mark.parametrize("read_only", [False, True])
@pytest.mark.parametrize("completion", ["recover", "send"])
def test_recovery_completes_result_after_commit_handling(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    read_only: bool,
    completion: str,
) -> None:
    driver = _driver(env)
    core_ = _core(env, driver)
    original = core_._record_exit
    stopped = False

    def stop_once(
        run: record.Run, code: int, message: str | None, **changes: object
    ) -> record.Run:
        nonlocal stopped
        if code == 0 and not stopped:
            stopped = True
            raise KeyboardInterrupt
        return original(run, code, message, **changes)

    monkeypatch.setattr(core_, "_record_exit", stop_once)
    text = "Task\n@reply done\n" if read_only else "Task\n@write a value\n@reply done\n"
    assert _start(core_, repo, _brief(tmp_path, text), read_only=read_only) == 74
    run_id = _run_id(capsys.readouterr().out)
    run = record.load(run_id, env)
    assert run.turn_state == (record.COLLECTED if read_only else record.COMMITTED)
    before = record.load_outcome(run, 1)
    assert before["exit"] is None and before["seconds"] is not None
    temporary = paths.ensure_run_tmp_dir(run_id, env)
    assert core_.execute(lambda: core_.close_settled(run_id)) == exits.REFUSED
    diagnostics = capsys.readouterr().err
    assert "still needs result collection" in diagnostics
    assert f"next: emb run --recover {run_id} (finishes the saved turn)" in diagnostics
    assert record.load(run_id, env) == run and record.load_outcome(run, 1) == before
    assert temporary.is_dir() and not driver.closed
    assert session_folder(tmp_path, run_id).exists() and Path(run.worktree).is_dir()
    if completion == "send":
        message = _brief(tmp_path, "@reply next\n", "next.md")
        assert core_.execute(lambda: core_.send(run_id, message)) == 0
    else:
        assert core_.execute(lambda: core_.recover(run_id)) == 0
    after = record.load_outcome(run, 1)
    assert after["exit"] == 0
    assert after["seconds"] >= before["seconds"]
    turns, errors = record.turn_results(record.load(run_id, env))
    assert not errors
    assert [turn["turn"] for turn in turns] == ([1, 2] if completion == "send" else [1])


def test_driver_error_after_forced_close_is_72(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[int] = []

    def close_then_fail(run: record.Run) -> None:
        calls.append(1)
        if len(calls) == 2:
            _core(env).close(run.id, force=True)
            raise engines.DriverError("the session's files are gone")

    driver = _driver(env, on_wait=close_then_fail)
    code = _start(_core(env, driver), repo, _brief(tmp_path, "Task\n@hang\n"))
    out, err = capsys.readouterr()
    assert code == 72
    assert "was closed" in err
    assert record.load(_run_id(out), env).status == record.CLOSED


def test_close_while_waiting_stops_the_waiting_command_with_72(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[int] = []

    def close_once(run: record.Run) -> None:
        calls.append(1)
        if len(calls) == 2:
            _core(env).close(run.id, force=True)

    driver = _driver(env, on_wait=close_once)
    code = _start(_core(env, driver), repo, _brief(tmp_path, "Task\n@hang\n"))
    out, err = capsys.readouterr()
    assert code == 72
    run = record.load(_run_id(out), env)
    assert run.status == record.CLOSED
    assert "was closed" in err


# Start refusals


@pytest.mark.parametrize("dry_run", [False, True])
def test_missing_files_are_66(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    dry_run: bool,
) -> None:
    missing = tmp_path / "none.md"
    assert _start(_core(env), repo, str(missing), dry_run=dry_run) == 66
    assert f"{missing} does not exist" in capsys.readouterr().err
    brief = _brief(tmp_path, "Task\n")
    assert (
        _start(_core(env), repo, brief, read=(str(tmp_path / "gone"),), dry_run=dry_run)
        == 66
    )
    assert _start(_core(env), tmp_path / "nowhere", brief, dry_run=dry_run) == 66
    err = capsys.readouterr().err
    assert "does not exist" in err
    assert not paths.runs_dir(env).exists()


@pytest.mark.parametrize("dry_run", [False, True])
def test_not_a_checkout_is_65(
    tmp_path: Path,
    env: dict[str, str],
    capsys: pytest.CaptureFixture[str],
    dry_run: bool,
) -> None:
    folder = tmp_path / "plain"
    folder.mkdir()
    assert _start(_core(env), folder, _brief(tmp_path, "Task\n"), dry_run=dry_run) == 65
    assert "not in a git checkout" in capsys.readouterr().err


@pytest.mark.parametrize("dry_run", [False, True])
def test_empty_brief_is_64(
    tmp_path: Path, env: dict[str, str], repo: Path, dry_run: bool
) -> None:
    assert _start(_core(env), repo, _brief(tmp_path, "\n  \n"), dry_run=dry_run) == 64


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("trailer", ["", "\n", "Co-Authored-By: X\nOther: Y"])
def test_invalid_trailer_is_64(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    dry_run: bool,
    trailer: str,
) -> None:
    assert (
        _start(
            _core(env), repo, _brief(tmp_path, "Task\n"),
            trailers=(trailer,), dry_run=dry_run,
        )
        == 64
    )  # fmt: skip
    assert "is not one line" in capsys.readouterr().err
    assert not paths.runs_dir(env).exists()


@pytest.mark.parametrize(
    ("settings", "options", "needle"),
    [
        ({"engine.claude": "off"}, {}, "claude is switched off"),
        ({"single.writer": "ask"}, {}, "menu row single.writer is ask"),
        ({"single.writer": "auto"}, {}, "menu row single.writer is auto"),
        ({"single.writer": "codex:gpt-5"}, {}, "names codex, not claude"),
        ({"single.writer_as": "subagent"}, {}, "runs as a subagent inside Claude"),
        ({}, {"effort": "extreme"}, "does not take the effort 'extreme'"),
        ({}, {"claim": "never-claimed"}, "claim never-claimed is unknown"),
        ({}, {"claim": "../bad"}, "is not a valid id"),
    ],
)
@pytest.mark.parametrize("dry_run", [False, True])
def test_selection_refusals_are_64(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    settings: dict[str, object],
    options: dict[str, object],
    needle: str,
    dry_run: bool,
) -> None:
    if settings:
        choices.set_settings(settings, env=env)
    assert (
        _start(_core(env), repo, _brief(tmp_path, "Task\n"), dry_run=dry_run, **options)
        == 64
    )
    assert needle in capsys.readouterr().err
    assert not paths.runs_dir(env).exists()


def test_switched_off_engine_named_explicitly_is_64(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    choices.set_settings({"engine.claude": "off"}, env=env)
    code = _start(_core(env), repo, _brief(tmp_path, "Task\n"), model="opus")
    assert code == 64
    err = capsys.readouterr().err
    assert err.splitlines()[-1] == (
        "owner: switch claude on: emb choices --set engine.claude=on"
    )


def test_claimed_choice_selects_the_model(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    choices.set_settings({"shortlist.claude": ["opus@high", "haiku@low"]}, env=env)
    choices.set_once({"single.writer": "claude:haiku"}, env=env)
    choices.claim("run-claim-1", env=env)
    before = choices.read("run-claim-1", env=env)
    assert (
        _start(
            _core(env), repo, _brief(tmp_path, "Task\n"),
            claim="run-claim-1", dry_run=True,
        )
        == 0
    )  # fmt: skip
    assert capsys.readouterr().out == (
        "Team, Single tasks Writer: claude haiku · low (single.writer)\n"
    )
    assert choices.read("run-claim-1", env=env) == before
    code = _start(_core(env), repo, _brief(tmp_path, "Task\n"), claim="run-claim-1")
    out, _ = capsys.readouterr()
    assert code == 0
    run = record.load(_run_id(out), env)
    assert (run.model, run.effort, run.claim) == ("haiku", "low", "run-claim-1")


def test_broken_opencode_preflight_has_no_install_command(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Preflight reports Desktop repair even with a cached missing CLI."""
    environment = {"HOME": str(tmp_path), "PATH": str(tmp_path)}
    desktop = tmp_path / "opencode"
    monkeypatch.setattr(status, "_OPENCODE_DESKTOP", str(desktop))
    monkeypatch.setattr(status, "_OPENCODE_CLI", str(tmp_path / "opencode-cli"))
    status.read(environment)
    desktop.touch(mode=0o755)
    with pytest.raises(RunError, match="https://opencode.ai/download") as caught:
        Core(environment)._check_connected("opencode")
    assert caught.value.code == exits.UNAVAILABLE
    assert caught.value.variant is None and caught.value.context["fix"] is None


def test_disconnected_engine_is_69_before_menu_row(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    engine_cache(env, {"claude": False})
    choices.set_settings({"single.writer": "ask"}, env=env)
    assert _start(_core(env), repo, _brief(tmp_path, "Task\n")) == 69
    err = capsys.readouterr().err
    assert "claude is not connected: signed out" in err
    assert err.splitlines()[-1] == "owner: claude login"


def test_missing_status_cache_is_refreshed_once(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    Path(env["XDG_CACHE_HOME"], "ember", "engines.json").unlink()
    bin_dir = Path(env["PATH"].split(":")[0])
    for name in ("claude", "codex", "opencode"):
        (bin_dir / name).write_text("#!/bin/sh\nexit 1\n")
        (bin_dir / name).chmod(0o755)
    assert _start(_core(env), repo, _brief(tmp_path, "Task\n")) == 69
    assert Path(env["XDG_CACHE_HOME"], "ember", "engines.json").exists()
    assert "claude is not connected" in capsys.readouterr().err


def test_missing_driver_is_69(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def missing(name: str) -> Driver:
        raise engines.DriverMissingError(f"Ember has no driver for {name}")

    core_ = Core(env, load_driver=missing)
    assert _start(core_, repo, _brief(tmp_path, "Task\n")) == 69
    err = capsys.readouterr().err
    assert "Ember has no driver for claude" in err
    assert err.splitlines()[-1] == (
        "owner: this Ember build has no driver for claude; update Ember"
    )


def test_subagent_row_is_ignored_with_explicit_model(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    choices.set_settings({"single.writer_as": "subagent"}, env=env)
    code = _start(_core(env), repo, _brief(tmp_path, "Task\n"), model="opus")
    out, err = capsys.readouterr()
    assert code == 0, err
    run = record.load(_run_id(out), env)
    # The row's effort is high; the driver's default is medium.
    assert (run.model, run.effort) == ("opus", "medium")


@pytest.mark.parametrize(
    ("error", "code", "last"),
    [
        (
            paths.RuntimeDirError("XDG_RUNTIME_DIR is unset"),
            69,
            "owner: set XDG_RUNTIME_DIR to a private folder of this user "
            "(the message names the problem)",
        ),
        (
            sandbox.SandboxError("no bwrap"),
            69,
            "owner: install or connect claude; emb engines shows what is missing",
        ),
        (OSError("disk full"), 1, "next: emb run --status"),
        (ValueError("bad"), 1, "next: emb run --status"),
    ],
)
def test_start_failure_after_the_run_folder_exists_is_recorded(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    error: Exception,
    code: int,
    last: str,
) -> None:
    class Raising(StubDriver):
        def command(self, run: record.Run, first_message: str) -> LaunchSpec:
            raise error

    driver = Raising("claude", script_path(env))
    assert _start(_core(env, driver), repo, _brief(tmp_path, "Task\n")) == code
    out, err = capsys.readouterr()
    assert err.splitlines()[-1] == last
    run = record.load(_run_id(out), env)
    assert run.status == record.FAILED
    assert run.last_exit == code
    assert str(error) in (run.last_reason or "")
    if last.startswith("owner:"):
        assert run.owner_wait == (last,)
        assert _core(env).step(run) == ("owner", None)


def test_failed_start_calls_driver_close_and_keeps_the_start_error(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    closed: list[str] = []

    class Raising(StubDriver):
        def command(self, run: record.Run, first_message: str) -> LaunchSpec:
            raise OSError("disk full")

        def close(self, run: record.Run) -> None:
            closed.append(run.id)
            raise RuntimeError("clean-up failed too")

    driver = Raising("claude", script_path(env))
    assert _start(_core(env, driver), repo, _brief(tmp_path, "Task\n")) == 1
    out = capsys.readouterr().out
    run_id = _run_id(out)
    assert closed == [run_id]
    assert "disk full" in (record.load(run_id, env).last_reason or "")


def test_preparation_settings_database_error_is_69(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = paths.settings_db_path(env)
    path.unlink()
    path.write_bytes(b"not a database at all, just bytes" * 10)
    assert _start(_core(env), repo, _brief(tmp_path, "Task\n")) == 69
    err = capsys.readouterr().err
    assert "settings database" in err
    assert "worktree.prepare" in err
    assert err.splitlines()[-1].startswith("owner: ")


@pytest.mark.parametrize("dry_run", [False, True])
def test_repository_without_main_checkout_is_70(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    dry_run: bool,
) -> None:
    bare = tmp_path / "bare.git"
    git(tmp_path, "clone", "-q", "--bare", str(repo), str(bare), env=env)
    linked = tmp_path / "linked"
    git(bare, "worktree", "add", "-q", str(linked), "main", env=env)
    assert _start(_core(env), linked, _brief(tmp_path, "Task\n"), dry_run=dry_run) == 70
    assert "has no main checkout" in capsys.readouterr().err
    assert not paths.runs_dir(env).exists()


def test_read_only_run_from_bare_backed_checkout(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bare = tmp_path / "bare.git"
    git(tmp_path, "clone", "-q", "--bare", str(repo), str(bare), env=env)
    linked = tmp_path / "linked"
    git(bare, "worktree", "add", "-q", str(linked), "main", env=env)
    assert (
        _start(
            _core(env),
            linked,
            _brief(tmp_path, "Review\n@reply fine\n"),
            read_only=True,
        )
        == 0
    )
    captured = capsys.readouterr()
    run = record.load(_run_id(captured.out), env)
    assert run.status == record.WAITING
    assert run.read_only and run.branch is None
    assert run.repo == str(linked)
    assert run.worktree == str(paths.worktree_path(run.id, env))
    assert run.detached
    assert run.main is None
    assert run.common == str(bare)
    assert (run.folder / "turn-1.md").read_text() == "fine"


def test_run_from_linked_worktree_uses_main_checkout(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", "-b", "side", str(linked), env=env)
    code = _start(_core(env), linked / ".", _brief(tmp_path, "Task\n"))
    out, err = capsys.readouterr()
    assert code == 0, err
    run = record.load(_run_id(out), env)
    assert run.repo == str(linked)
    assert run.worktree == str(paths.worktree_path(run.id, env))
    assert not Path(run.worktree).is_relative_to(repo)


def test_tmux_missing_is_69(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (Path(env["PATH"].split(":")[0]) / "tmux").unlink()
    assert _start(_core(env), repo, _brief(tmp_path, "Task\n")) == 69
    assert capsys.readouterr().err.splitlines()[-1] == "owner: install tmux"


def test_engine_that_exits_before_ready_is_71(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    class Broken(StubDriver):
        def command(self, run: record.Run, first_message: str) -> LaunchSpec:
            return LaunchSpec(
                argv=("false",), cwd=Path(run.worktree), first_message="x"
            )

    code = _start(
        _core(env, Broken("claude", script_path(env))), repo, _brief(tmp_path, "T\n")
    )
    out, err = capsys.readouterr()
    assert code == 71
    assert "exited before it took its brief" in err
    run = record.load(_run_id(out), env)
    assert run.status == record.FAILED
    assert run.turn == 0


# Sandbox


def test_sandbox_none_warns_and_is_recorded(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    core_ = _core(env, _driver(env, "codex"))
    code = _start(
        core_, repo, _brief(tmp_path, "Task\n"), engine="codex", model="gpt-5"
    )
    out, err = capsys.readouterr()
    assert code == 0, err
    assert "WARNING: codex runs without a sandbox" in err
    run = record.load(_run_id(out), env)
    assert run.sandbox == "none"
    assert (run.model, run.effort) == ("gpt-5", "medium")


def test_claude_sandbox_off_warns(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = _start(_core(env), repo, _brief(tmp_path, "Task\n"))
    out, err = capsys.readouterr()
    assert code == 0, err
    assert "WARNING: claude runs without a sandbox" in err
    assert record.load(_run_id(out), env).sandbox == "none"


@pytest.mark.parametrize(("engine", "model"), [("claude", "opus"), ("codex", "gpt-5")])
def test_sandbox_on_without_bwrap_is_69(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    engine: str,
    model: str,
) -> None:
    choices.set_settings({f"sandbox.{engine}": "on"}, env=env)
    core_ = _core(env, _driver(env, engine))
    code = _start(core_, repo, _brief(tmp_path, "Task\n"), engine=engine, model=model)
    assert code == 69
    err = capsys.readouterr().err
    assert "bwrap is not" in err
    assert err.splitlines()[-1] == (
        "owner: install bubblewrap (the bwrap command) or make it work, "
        f"or set sandbox.{engine} to off"
    )
    assert not paths.runs_dir(env).exists()


def test_sandbox_on_with_a_blocked_bwrap_is_69(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bwrap = Path(env["PATH"].split(":")[0]) / "bwrap"
    bwrap.write_text(
        "#!/bin/sh\necho 'bwrap: setting up uid map: denied' >&2\nexit 1\n"
    )
    bwrap.chmod(0o755)
    choices.set_settings({"sandbox.claude": "on"}, env=env)
    code = _start(_core(env), repo, _brief(tmp_path, "Task\n"))
    assert code == 69
    err = capsys.readouterr().err
    assert "setting up uid map: denied" in err
    assert err.splitlines()[-1].endswith("or set sandbox.claude to off")
    assert not paths.runs_dir(env).exists()


def test_claude_run_records_its_sandbox_network_and_read_paths(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sandbox, "require", lambda engine, env=None: None)
    shared = tmp_path / "shared"
    shared.mkdir()
    extra = tmp_path / "extra"
    extra.mkdir()
    choices.set_settings(
        {
            "sandbox.claude": "on",
            "worker.network": "on",
            "sandbox.read": [str(shared)],
        },
        env=env,
    )
    code = _start(_core(env), repo, _brief(tmp_path, "Task\n"), read=(str(extra),))
    out, err = capsys.readouterr()
    assert code == 0, err
    assert sandbox.none_warning("claude") not in err
    run = record.load(_run_id(out), env)
    assert run.sandbox == "bubblewrap"
    assert run.network is True
    assert run.read == (str(extra),)
    assert run.read_effective == (str(shared), str(extra))
    saved = (run.folder / record.BRIEF_NAME).read_text()
    assert [line for line in saved.splitlines() if line.startswith("- ")] == [
        f"- {shared}",
        f"- {extra}",
    ]


def test_session_runs_the_command_from_a_launch_script(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = _start(_core(env), repo, _brief(tmp_path, "Task\n"))
    out, err = capsys.readouterr()
    assert code == 0, err
    run = record.load(_run_id(out), env)
    launch = run.folder / core.LAUNCH_NAME
    assert stat.S_IMODE(launch.stat().st_mode) == 0o600
    text = launch.read_text()
    assert text.startswith("exec ")
    assert str(script_path(env)) in text


def test_sandboxed_run_creates_the_workers_cache(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sandbox, "require", lambda engine, env=None: None)
    choices.set_settings({"sandbox.claude": "on"}, env=env)
    code = _start(_core(env), repo, _brief(tmp_path, "Task\n"))
    assert code == 0, capsys.readouterr().err
    folder = paths.worker_cache_dir(env)
    assert folder.is_dir()
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700


def test_sandboxed_run_whose_workers_cache_cannot_be_made_is_69(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sandbox, "require", lambda engine, env=None: None)
    choices.set_settings({"sandbox.claude": "on"}, env=env)
    folder = paths.worker_cache_dir(env)
    folder.parent.mkdir(parents=True, exist_ok=True)
    folder.write_text("")
    code = _start(_core(env), repo, _brief(tmp_path, "Task\n"))
    assert code == 69
    err = capsys.readouterr().err
    assert f"cannot create the workers' cache folder {folder}" in err
    assert err.splitlines()[-1] == (
        f"owner: make {folder} a folder you can write, or set XDG_CACHE_HOME"
    )
    assert not paths.runs_dir(env).exists()


def test_sandboxed_workers_cache_inside_embers_config_folder_is_69(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    env["XDG_CACHE_HOME"] = env["XDG_CONFIG_HOME"]
    engine_cache(env, {})
    choices.set_settings({"sandbox.claude": "on"}, env=env)
    code = _start(_core(env), repo, _brief(tmp_path, "Task\n"))
    assert code == 69
    err = capsys.readouterr().err
    assert err.splitlines()[-1] == (
        f"owner: set XDG_CACHE_HOME so that {paths.worker_cache_dir(env)} is "
        f"outside {paths.config_dir(env)}, or set sandbox.claude to off"
    )


def test_codex_sandbox_conflict_is_69(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    choices.set_settings({"sandbox.codex": "on"}, env=env)
    (repo / ".codex").mkdir()
    (repo / ".codex" / "config.toml").write_text('sandbox_mode = "danger"\n')
    core_ = _core(env, _driver(env, "codex"))
    code = _start(
        core_, repo, _brief(tmp_path, "Task\n"), engine="codex", model="gpt-5"
    )
    assert code == 69
    err = capsys.readouterr().err
    assert str(repo / ".codex" / "config.toml") in err
    assert err.splitlines()[-1].startswith("owner: remove the sandbox_mode key from ")
    assert not paths.runs_dir(env).exists()


@pytest.mark.parametrize("inside", ["checkout", "linked"])
def test_worktree_folder_inside_the_repository_is_69(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    inside: str,
) -> None:
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", "-b", "side", str(linked), env=env)
    folder = repo if inside == "checkout" else linked
    env["XDG_DATA_HOME"] = str(folder / "data")
    code = _start(_core(env), repo, _brief(tmp_path, "Task\n"))
    assert code == 69
    err = capsys.readouterr().err
    worktrees = folder / "data" / "ember" / "worktrees"
    assert (
        f"the worktree folder {worktrees} is inside the repository folder {folder}; "
        "XDG_DATA_HOME places it there"
    ) in err
    assert err.splitlines()[-1] == (
        f"owner: set XDG_DATA_HOME so that {worktrees} is outside every git checkout"
    )
    assert not paths.runs_dir(env).exists()
    assert not (folder / "data").exists()
    assert git(repo, "branch", "--list", "ember/*", env=env) == ""


def test_sandboxed_read_path_inside_embers_folder_is_69(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inside = paths.config_dir(env) / "notes"
    inside.mkdir(parents=True)
    choices.set_settings({"sandbox.claude": "on"}, env=env)
    code = _start(_core(env), repo, _brief(tmp_path, "Task\n"), read=(str(inside),))
    assert code == 69
    err = capsys.readouterr().err
    assert (
        f"the claude sandbox cannot start: the kept path {inside} is inside "
        f"{paths.config_dir(env)}, which the sandbox hides from every worker"
    ) in err
    assert err.splitlines()[-1] == (
        f"owner: leave {inside} out of sandbox.read and --read, "
        "or set sandbox.claude to off"
    )
    assert not paths.runs_dir(env).exists()


def test_sandboxed_worktree_inside_embers_state_folder_is_69(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    env["XDG_DATA_HOME"] = env["XDG_STATE_HOME"]
    choices.set_settings({"sandbox.claude": "on"}, env=env)
    code = _start(_core(env), repo, _brief(tmp_path, "Task\n"))
    assert code == 69
    err = capsys.readouterr().err
    assert f"is inside {paths.state_dir(env)}, which the sandbox hides" in err
    assert err.splitlines()[-1] == (
        f"owner: set XDG_DATA_HOME so that {paths.worktrees_dir(env)} is outside "
        f"{paths.state_dir(env)}, or set sandbox.claude to off"
    )
    assert not paths.runs_dir(env).exists()


def test_unsandboxed_read_path_inside_embers_folder_starts(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inside = paths.config_dir(env) / "notes"
    inside.mkdir(parents=True)
    code = _start(_core(env), repo, _brief(tmp_path, "Task\n"), read=(str(inside),))
    assert code == 0, capsys.readouterr().err


def test_codex_sandbox_conflict_in_the_new_worktree_is_69(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sandbox, "require", lambda engine, env=None: None)
    choices.set_settings({"sandbox.codex": "on"}, env=env)
    (repo / ".codex").mkdir()
    (repo / ".codex" / "config.toml").write_text('sandbox_mode = "danger"\n')
    git(repo, "add", "-A", env=env)
    git(repo, "commit", "-q", "-m", "codex config", env=env)
    # The main checkout no longer has the file; the commit still does.
    (repo / ".codex" / "config.toml").unlink()
    core_ = _core(env, _driver(env, "codex"))
    code = _start(
        core_, repo, _brief(tmp_path, "Task\n"), engine="codex", model="gpt-5"
    )
    out, err = capsys.readouterr()
    assert code == 69
    run = record.load(_run_id(out), env)
    conflict = Path(run.worktree) / ".codex" / "config.toml"
    assert str(conflict) in err
    assert err.splitlines()[-1].startswith("owner: remove the sandbox_mode key from ")
    assert run.status == record.FAILED
    assert conflict.exists()
    assert git(repo, "branch", "--list", run.branch or "", env=env)


def _bare_run(
    env: dict[str, str], tmp_path: Path, engine: str, provider: str
) -> record.Run:
    return record.Run(
        id=f"{engine}-20260101-000000-abcdef",
        engine=engine,
        model="m",
        effort=None,
        read_only=False,
        repo=str(tmp_path),
        worktree=str(tmp_path / "wt"),
        branch="b",
        base="0" * 40,
        sandbox=provider,
        network=False,
        read=(str(tmp_path / "extra"),),
        read_effective=(str(tmp_path / "setting"), str(tmp_path / "extra")),
        trailers=(),
        claim=None,
        status=record.STARTING,
        turn=0,
        turn_state=None,
        reply=None,
        expected_head=None,
        started_at=1.0,
        updated_at=1.0,
        ended_at=None,
        last_exit=None,
        last_reason=None,
        commits=(),
        subject="s",
        folder=tmp_path,
        env=env,
    )


def test_codex_command_gets_the_permission_profile(
    tmp_path: Path, env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "wt").mkdir()
    (tmp_path / "setting").mkdir()
    monkeypatch.setattr(sandbox, "codex_bwrap", lambda binary, env=None: ("b", None))
    run = replace(_bare_run(env, tmp_path, "codex", "codex"), network=True)
    spec = LaunchSpec(argv=("codex", "--model", "m"), cwd=tmp_path / "wt")
    wrapped = _core(env)._sandboxed(spec, run, tmp_path / ".git")
    assert wrapped.argv[0] == "codex"
    assert wrapped.argv[1] == "-c"
    assert wrapped.argv[-2:] == ("--model", "m")
    assert any("default_permissions" in arg for arg in wrapped.argv)
    assert "permissions.ember.network.enabled=true" in wrapped.argv
    assert "PATH" not in wrapped.env


@pytest.mark.parametrize("engine", ["codex", "opencode"])
@pytest.mark.parametrize(
    ("read_only", "detached"), [(False, False), (True, False), (True, True)]
)
def test_sandbox_permissions_allow_detached_review_builds(
    tmp_path: Path,
    env: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    engine: str,
    read_only: bool,
    detached: bool,
) -> None:
    worktree = tmp_path / "wt"
    env["TMPDIR"] = str(tmp_path / "owner-tmp")
    worktree.mkdir()
    common = tmp_path / ".git"
    common.mkdir()
    monkeypatch.setattr(sandbox, "codex_bwrap", lambda binary, env=None: ("b", None))
    saved = replace(
        _bare_run(
            env, tmp_path, engine, "codex" if engine == "codex" else "bubblewrap"
        ),
        read_only=read_only,
        detached=detached,
    )
    spec = LaunchSpec(argv=(engine,), cwd=worktree)
    wrapped = _core(env)._sandboxed(spec, saved, common)
    assert "TMPDIR" not in wrapped.env
    writable = detached or not read_only
    if engine == "codex":
        config = tomllib.loads(
            "\n".join(
                wrapped.argv[i + 1] for i, arg in enumerate(wrapped.argv) if arg == "-c"
            )
        )
        profile = config["permissions"]["ember"]
        assert profile["extends"] == (":workspace" if writable else ":read-only")
        assert profile["filesystem"][str(worktree)] == ("write" if writable else "read")
        assert profile["filesystem"][str(common)] == "read"
        assert ":slash_tmp" not in profile["filesystem"]
        temporary = paths.run_tmp_dir(saved.id, env)
        assert config["shell_environment_policy"]["set"]["TMPDIR"] == str(temporary)
        assert profile["filesystem"][str(temporary)] == "write"
        assert profile["filesystem"][str(worktree / ".git")] == "read"
    else:
        mounts = list(
            zip(wrapped.argv, wrapped.argv[1:], wrapped.argv[2:], strict=False)
        )
        assert (("--bind", str(worktree), str(worktree)) in mounts) is writable
        assert ("--ro-bind", str(common), str(common)) in mounts


def test_codex_without_a_system_bwrap_uses_the_bundled_one(
    tmp_path: Path, env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "wt").mkdir()
    folder = tmp_path / "bundled"
    monkeypatch.setattr(sandbox, "codex_bwrap", lambda binary, env=None: ("b", folder))
    run = _bare_run(env, tmp_path, "codex", "codex")
    spec = LaunchSpec(argv=("codex",), cwd=tmp_path / "wt")
    wrapped = _core(env)._sandboxed(spec, run, tmp_path / ".git")
    assert wrapped.env["PATH"] == f"{folder}:{env['PATH']}"


def test_opencode_command_runs_inside_bwrap(
    tmp_path: Path, env: dict[str, str]
) -> None:
    (tmp_path / "wt").mkdir()
    (tmp_path / "extra").mkdir()
    run = _bare_run(env, tmp_path, "opencode", "bubblewrap")
    spec = LaunchSpec(argv=("opencode", "run"), cwd=tmp_path / "wt")
    wrapped = _core(env)._sandboxed(spec, run, tmp_path / ".git")
    assert wrapped.argv[0] == "bwrap"
    assert wrapped.argv[-2:] == ("opencode", "run")
    extra = str(tmp_path / "extra")
    assert ("--ro-bind", extra, extra) in zip(
        wrapped.argv, wrapped.argv[1:], wrapped.argv[2:], strict=False
    )


def test_a_launch_names_the_engine_binary_the_sandbox_keeps(
    tmp_path: Path, env: dict[str, str]
) -> None:
    home = Path(env["HOME"])
    folder = home / ".opencode" / "bin"
    folder.mkdir(parents=True)
    binary = folder / "opencode"
    binary.write_text("#!/bin/sh\n")
    binary.chmod(0o755)
    (tmp_path / "wt").mkdir()
    run = _bare_run(env, tmp_path, "opencode", "bubblewrap")
    spec = LaunchSpec(
        argv=("sh", "-c", "script", "ember", str(binary)),
        cwd=tmp_path / "wt",
        binary=str(binary),
    )
    wrapped = _core(env)._sandboxed(spec, run, tmp_path / ".git")
    assert ("--ro-bind", str(folder), str(folder)) in zip(
        wrapped.argv, wrapped.argv[1:], wrapped.argv[2:], strict=False
    )
    without = _core(env)._sandboxed(
        LaunchSpec(argv=spec.argv, cwd=spec.cwd), run, tmp_path / ".git"
    )
    assert ("--ro-bind", str(folder), str(folder)) not in zip(
        without.argv, without.argv[1:], without.argv[2:], strict=False
    )


@pytest.mark.parametrize(
    ("engine", "provider"), [("claude", "none"), ("claude", "bubblewrap")]
)
def test_claude_and_no_sandbox_leave_the_command(
    tmp_path: Path, env: dict[str, str], engine: str, provider: str
) -> None:
    run = _bare_run(env, tmp_path, engine, provider)
    spec = LaunchSpec(argv=("claude",), cwd=tmp_path)
    assert _core(env)._sandboxed(spec, run, tmp_path) == spec
    codex = _bare_run(env, tmp_path, "codex", "none")
    assert _core(env)._sandboxed(spec, codex, tmp_path) == spec


# Commands on a run


def _started(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    text: str = "Task\n",
    driver: Driver | None = None,
) -> str:
    code = _start(_core(env, driver), repo, _brief(tmp_path, text))
    out, err = capsys.readouterr()
    assert code == 0, err
    return _run_id(out)


def test_second_command_on_a_run_is_75(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_id = _started(tmp_path, env, repo, capsys)
    holder = _core(env)
    with holder._turn_lock(run_id):
        core_ = _core(env)
        assert core_.execute(lambda: core_.recover(run_id)) == 75
        message = _brief(tmp_path, "more\n", "m.md")
        assert core_.execute(lambda: core_.send(run_id, message)) == 75
        assert core_.execute(lambda: core_.close(run_id)) == 75
        assert core_.execute(lambda: core_.status(run_id)) == 0
        assert core_.execute(lambda: core_.screen(run_id)) == 0
    err = capsys.readouterr().err
    assert f"another emb run command is working on {run_id}" in err


def test_send_while_busy_is_75(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    driver = _driver(env, idle=engines.BUSY)
    run_id = _started(tmp_path, env, repo, capsys, driver=driver)
    message = _brief(tmp_path, "more\n", "m.md")
    core_ = _core(env, driver)
    assert core_.execute(lambda: core_.send(run_id, message)) == 75
    err = capsys.readouterr().err
    assert err.splitlines()[-1].startswith(f"next: emb run --recover {run_id}")


def test_send_to_dead_session_is_72(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_id = _started(tmp_path, env, repo, capsys)
    kill_sessions(tmp_path)
    folder = session_folder(tmp_path, run_id)
    deadline = time.monotonic() + 5
    while (Path("/proc") / (folder / "pid").read_text()).exists():
        assert time.monotonic() < deadline
        time.sleep(0.02)
    message = _brief(tmp_path, "more\n", "m.md")
    core_ = _core(env)
    assert core_.execute(lambda: core_.send(run_id, message)) == 72
    err = capsys.readouterr().err
    assert "has ended" in err
    status_out = _status(env, run_id, capsys)
    assert status_out["session_state"] == "dead"


class _SendFails(StubDriver):
    def __init__(self, *args: Any, **kwargs: Any) -> None:  # noqa: ANN401
        super().__init__(*args, **kwargs)
        self.failure: BaseException | None = None

    def send(self, run: record.Run, text: str) -> None:
        if self.failure is not None:
            raise self.failure
        super().send(run, text)


@pytest.mark.parametrize(
    ("failure", "code"),
    [(engines.DriverError("paste failed"), 71), (KeyboardInterrupt(), 74)],
)
def test_failed_send_keeps_hook_output_until_delivery(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    failure: BaseException,
    code: int,
) -> None:
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\necho first refusal\nexit 1\n")
    hook.chmod(0o755)
    driver = _SendFails("claude", script_path(env))
    core_ = _core(env, driver)
    assert _start(core_, repo, _brief(tmp_path, "Task\n@write y.txt y\n")) == 77
    run_id = _run_id(capsys.readouterr().out)
    run = record.load(run_id, env)
    refusal = run.folder / core.HOOK_REFUSAL_NAME
    hook.write_text("#!/bin/sh\necho refreshed refusal\nexit 1\n")
    driver.failure = failure
    message = _brief(tmp_path, "@write y.txt fixed\n", "correction.md")
    assert core_.execute(lambda: core_.send(run_id, message)) == code
    assert refusal.read_text() == "refreshed refusal\n"
    after = record.load(run_id, env)
    assert after.turn == run.turn
    assert after.turn_state == record.COLLECTED
    assert after.expected_head == run.expected_head
    driver.failure = None
    assert core_.execute(lambda: core_.send(run_id, message)) == 77
    sent = [event["text"] for event in _events(tmp_path, run_id) if "text" in event][-1]
    assert "refreshed refusal\n```\n\n@write y.txt fixed\n" in sent
    assert record.load(run_id, env).turn == 2
    hook.unlink()
    assert core_.execute(lambda: core_.recover(run_id)) == 0
    assert not refusal.exists()


@pytest.mark.parametrize(
    ("output", "tail", "cut", "fence"),
    [
        (
            "\n".join(map(str, range(205))),
            "\n".join(map(str, range(5, 205))),
            True,
            "```",
        ),
        ("a" * 70000, "a" * 65536, True, "```"),
        ("\u20ac" * 30000, "\u20ac" * (65536 // 3), True, "```"),
        ("a\n" * 201 + "z" * 70000, "z" * 65536, True, "```"),
        ("```\nstdout\n```\nstderr  \n", "```\nstdout\n```\nstderr  \n", False, "````"),
    ],
    ids=["lines", "bytes", "utf8", "both", "fences"],
)
def test_hook_output_message_limits(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    output: str,
    tail: str,
    cut: bool,
    fence: str,
) -> None:
    run_id = _started(tmp_path, env, repo, capsys)
    run = record.load(run_id, env)
    refusal = run.folder / core.HOOK_REFUSAL_NAME
    record.write_private(refusal, output)
    message = _core(env)._hook_message(run, "Correction\n")
    end = "" if tail.endswith("\n") else "\n"
    assert message.startswith(
        "The commit hook refused your last turn's commit:\n\n"
        f"{fence}\n{tail}{end}{fence}"
    )
    assert ("[Hook output cut" in message) == cut
    assert message.endswith("\n\nCorrection\n")
    assert len(tail.encode("utf-8")) <= 65536
    assert len(tail.splitlines()) <= 200
    assert refusal.read_text() == output


@pytest.mark.parametrize(
    ("failure", "code"),
    [(engines.DriverError("paste failed"), 71), (KeyboardInterrupt(), 74)],
)
def test_send_that_fails_before_delivery_restores_the_turn(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    failure: BaseException,
    code: int,
) -> None:
    driver = _SendFails("claude", script_path(env))
    run_id = _started(tmp_path, env, repo, capsys, driver=driver)
    before = record.load(run_id, env)
    driver.failure = failure
    message = _brief(tmp_path, "@write n.txt n\n", "m.md")
    core_ = _core(env, driver)
    assert core_.execute(lambda: core_.send(run_id, message)) == code
    err = capsys.readouterr().err
    assert err.splitlines()[-1] == (
        f"next: emb run --send {run_id} --message-file <file> "
        "(the message was not sent)"
    )
    run = record.load(run_id, env)
    assert (run.status, run.turn, run.turn_state, run.reply, run.expected_head) == (
        before.status,
        before.turn,
        before.turn_state,
        before.reply,
        before.expected_head,
    )
    assert run.last_exit == code
    driver.failure = None
    assert core_.execute(lambda: core_.send(run_id, message)) == 0
    assert record.load(run_id, env).turn == 2


def test_send_first_commits_a_collected_turn(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_id = _started(tmp_path, env, repo, capsys)
    run = record.load(run_id, env)
    run = record.update(run, {"turn_state": record.COLLECTED})
    Path(run.worktree, "left.txt").write_text("left\n")
    message = _brief(tmp_path, "@write next.txt n\n", "m.md")
    core_ = _core(env)
    assert core_.execute(lambda: core_.send(run_id, message)) == 0
    run = record.load(run_id, env)
    assert len(run.commits) == 2
    subjects = git(Path(run.worktree), "log", "--format=%s", env=env).splitlines()
    assert subjects[:2] == ["Task (turn 2)", "Task"]


FOREIGN = "1 message(s) in the session were not sent by Ember"


def test_send_refuses_a_session_holding_foreign_messages_before_committing(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    driver = _driver(env)
    run_id = _started(tmp_path, env, repo, capsys, driver=driver)
    run = record.update(record.load(run_id, env), {"turn_state": record.COLLECTED})
    Path(run.worktree, "left.txt").write_text("left\n")
    driver.foreign = FOREIGN
    message = _brief(tmp_path, "@write next.txt n\n", "m.md")
    core_ = _core(env, driver)
    assert core_.execute(lambda: core_.send(run_id, message)) == 75
    err = capsys.readouterr().err.splitlines()
    assert err[0] == (
        f"emb run: the session of {run_id} holds messages Ember did not send "
        f"({FOREIGN}); the lead asks the owner before going on"
    )
    assert err[1] == (
        f"next: ask the owner about the messages in the session of {run_id}; "
        "with their go-ahead, repeat the command with --force"
    )
    after = record.load(run_id, env)
    assert (after.turn, after.turn_state, after.commits) == (
        1,
        record.COLLECTED,
        run.commits,
    )
    assert core_.execute(lambda: core_.send(run_id, message, force=True)) == 0
    after = record.load(run_id, env)
    assert after.turn == 2
    assert len(after.commits) == 2
    assert driver.foreign is None


def test_send_with_force_keeps_the_busy_check(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    driver = _driver(env, idle=engines.BUSY, foreign=FOREIGN)
    run_id = _started(tmp_path, env, repo, capsys, driver=driver)
    message = _brief(tmp_path, "more\n", "m.md")
    core_ = _core(env, driver)
    assert core_.execute(lambda: core_.send(run_id, message, force=True)) == 75
    err = capsys.readouterr().err
    assert err.splitlines()[-1].startswith(f"next: emb run --recover {run_id}")
    assert driver.foreign_checks == 0


def test_close_refuses_a_session_holding_foreign_messages_unless_forced(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    driver = _driver(env, foreign=FOREIGN)
    run_id = _started(tmp_path, env, repo, capsys, driver=driver)
    core_ = _core(env, driver)
    assert core_.execute(lambda: core_.close(run_id)) == 75
    assert "repeat the command with --force" in capsys.readouterr().err
    assert record.load(run_id, env).status != record.CLOSED
    assert driver.closed == []
    assert core_.execute(lambda: core_.close(run_id, force=True)) == 0
    assert record.load(run_id, env).status == record.CLOSED


def test_recover_adopts_a_commit_it_made_but_did_not_record(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_id = _started(tmp_path, env, repo, capsys)
    run = record.update(record.load(run_id, env), {"turn_state": record.COLLECTED})
    worktree = Path(run.worktree)
    (worktree / "z.txt").write_text("z\n")
    git(worktree, "add", "-A", env=env)
    git(worktree, "commit", "-q", "-m", "Task", env=env)
    head = git(worktree, "rev-parse", "HEAD", env=env)
    core_ = _core(env)
    assert core_.execute(lambda: core_.recover(run_id)) == 0
    run = record.load(run_id, env)
    assert run.commits == (head,)
    assert run.turn_state == record.COMMITTED
    assert " · 1 files · turn 1" in capsys.readouterr().out


def test_recover_with_nothing_to_collect(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_id = _started(tmp_path, env, repo, capsys)
    core_ = _core(env)
    assert core_.execute(lambda: core_.recover(run_id)) == 0
    assert "nothing to recover" in capsys.readouterr().err


def test_unknown_run_is_64(
    env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    core_ = _core(env)
    assert core_.execute(lambda: core_.status("claude-none-000000")) == 64
    err = capsys.readouterr().err
    assert err.splitlines() == [
        "emb run: no run claude-none-000000",
        "next: emb run --status",
    ]


def test_screen_interrupt_and_attach(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    choices.set_settings({"terminal": "true"}, env=env)
    run_id = _started(tmp_path, env, repo, capsys)
    core_ = _core(env)
    assert core_.execute(lambda: core_.screen(run_id)) == 0
    assert capsys.readouterr().out == "turn 1 done\n"
    assert core_.execute(lambda: core_.interrupt(run_id)) == 0
    assert _events(tmp_path, run_id)[-1] == {"key": "C-c"}
    assert core_.execute(lambda: core_.attach(run_id)) == 0
    assert capsys.readouterr().out.startswith("window ")


def test_close_keeps_worktree_and_branch(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    driver = _driver(env)
    run_id = _started(tmp_path, env, repo, capsys, driver=driver)
    core_ = _core(env, driver)
    assert core_.execute(lambda: core_.close(run_id)) == 0
    assert capsys.readouterr().out == f"closed {run_id}\n"
    run = record.load(run_id, env)
    assert run.status == record.CLOSED
    assert run.ended_at is not None
    assert driver.closed == [run_id]
    assert not session_folder(tmp_path, run_id).exists()
    assert Path(run.worktree).is_dir()
    assert git(repo, "branch", "--list", run.branch or "", env=env)
    assert core_.execute(lambda: core_.close(run_id)) == 0
    message = _brief(tmp_path, "more\n", "m.md")
    assert core_.execute(lambda: core_.send(run_id, message)) == 72


def test_close_settled_checks_fresh_ownership_and_saves_terminal_changes(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver = _driver(env)
    run_id = _started(tmp_path, env, repo, capsys, "Task\n@write a value", driver)
    run = record.load(run_id, env)
    temporary = paths.ensure_run_tmp_dir(run_id, env)
    tmux.kill(run_id, env=env)
    core_ = _core(env, driver)
    command_lock = core_._turn_lock
    parent = record.parent("gapcheck")
    assert parent is not None

    @contextlib.contextmanager
    def parent_regains_run(name: str, variant: str | None = None) -> Iterator[None]:
        record.update(run, {"parent": parent})
        with command_lock(name, variant):
            yield

    def orphaned(current: record.Run) -> None:
        with (
            pytest.raises(RunError, match="another emb run command"),
            command_lock(current.id),
        ):
            pytest.fail("command lock was released during the precondition")
        if current.parent is not None:
            raise RunError(exits.REFUSED, "a parent holds this run", run=current.id)

    def terminal_changes(current: record.Run) -> Mapping[str, object]:
        assert current.status == record.WAITING and current.commits == run.commits
        return {"preserve_ignored": True}

    with monkeypatch.context() as patch:
        patch.setattr(core_, "_turn_lock", parent_regains_run)
        with pytest.raises(RunError, match="parent holds"):
            core_.close_settled(
                run_id, precondition=orphaned, terminal_changes=terminal_changes
            )
    assert temporary.exists() and driver.closed == []
    fresh = record.load(run_id, env)
    assert fresh.status == record.WAITING and not fresh.preserve_ignored
    record.update(fresh, {"parent": None})

    assert (
        core_.close_settled(
            run_id, precondition=orphaned, terminal_changes=terminal_changes
        )
        == 0
    )
    closed = record.load(run_id, env)
    assert closed.status == record.CLOSED and closed.preserve_ignored
    assert closed.commits == run.commits and closed.last_exit == run.last_exit
    assert Path(run.worktree, "a").read_text() == "value\n"
    assert git(repo, "branch", "--list", run.branch or "", env=env)
    assert not temporary.exists()
    assert core_.close_settled(run_id, terminal_changes=terminal_changes) == 0
    assert driver.closed == [run_id]


def test_close_settled_refuses_an_unreadable_pane(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver = _driver(env)
    run_id = _started(tmp_path, env, repo, capsys, driver=driver)
    temporary = paths.ensure_run_tmp_dir(run_id, env)

    def denied(run_id: str, *, env: Mapping[str, str]) -> int:
        raise tmux.TmuxError("cannot read the pane")

    monkeypatch.setattr(tmux, "pane_pid", denied)
    with pytest.raises(
        RunError, match="cannot verify the session.*cannot read the pane"
    ):
        _core(env, driver).close_settled(run_id)
    assert record.load(run_id, env).status == record.WAITING
    assert driver.closed == [] and temporary.exists()
    assert session_folder(tmp_path, run_id).exists()


def _orphan_writer(
    env: dict[str, str],
    tmp_path: Path,
    command: str = "gapcheck",
    parent_id: str | None = None,
    *,
    engine: str = "claude",
) -> record.Run:
    run = _bare_run(env, tmp_path, engine, "none")
    parent = record.parent(command, parent_id)
    assert parent is not None
    run = replace(
        run,
        folder=record.make_run_dir(run.id, env),
        status=record.WAITING,
        turn=1,
        turn_state=record.COMMITTED,
        parent={**parent, "start": parent["start"] + 1},
        commits=("1" * 40,),
        last_exit=0,
    )
    record.save(run)
    return run


def test_acknowledge_orphan_keeps_dirty_work_and_retries_temporary_cleanup(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver = _driver(env)
    run_id = _started(tmp_path, env, repo, capsys, "Task\n@write a value", driver)
    parent = record.parent("gapcheck")
    assert parent is not None
    run = record.update(
        record.load(run_id, env), {"parent": {**parent, "start": parent["start"] + 1}}
    )
    tmux.kill(run.id, env=env)
    head = git(repo, "rev-parse", run.branch or "", env=env)
    dirty = Path(run.worktree) / "a"
    dirty.write_text("uncommitted\n")
    untracked = dirty.with_name("notes.txt")
    untracked.write_text("local notes\n")
    temporary = paths.ensure_run_tmp_dir(run.id, env)

    def blocked(
        run_id: str, env: Mapping[str, str] | None = None, *, require_owner: bool
    ) -> bool:
        assert require_owner
        saved = record.load(run_id, env)
        assert saved.status == record.CLOSED and saved.acknowledged_at is not None
        raise PermissionError("denied by test")

    commands = _core(env, driver)
    preview = commands.orphan_close_preview(run.id)
    assert preview.refusal is None and preview.session == (core.MISSING, None)
    with monkeypatch.context() as patch:
        patch.setattr(paths, "remove_run_tmp_dir", blocked)
        report = commands.acknowledge_orphan(preview)
        assert report.cleanup_warnings and not report.shutdown_warnings
    warning = capsys.readouterr().err
    assert str(temporary) in warning and "denied by test" in warning
    assert temporary.is_dir()
    acknowledged = record.load(run.id, env)
    assert acknowledged.acknowledgement_reason == preview.reason
    assert acknowledged.commits == run.commits
    assert acknowledged.last_exit == run.last_exit
    assert acknowledged.last_reason == run.last_reason
    assert acknowledged.reply is not None and Path(acknowledged.reply).is_file()
    assert record.outcome_path(acknowledged, 1).is_file()
    assert _core(env, driver).acknowledge_orphan(preview) == core.OrphanCloseReport(
        (), ()
    )
    assert record.load(run.id, env) == acknowledged
    assert driver.closed == [run.id] and not temporary.exists()
    assert dirty.read_text() == "uncommitted\n"
    assert untracked.read_text() == "local notes\n"
    assert git(repo, "rev-parse", run.branch or "", env=env) == head


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"turn_state": record.SENT}, "not settled"),
        ({"turn_state": record.COLLECTED}, "not settled"),
        ({"owner_wait": ("Ask the owner",)}, "waiting for an owner decision"),
        ({"last_variant": "complete"}, "its completed outcome is unavailable"),
        (
            {"last_reason": "capacity retry delivery is uncertain; ask the lead"},
            "delivery of turn 1.* is uncertain",
        ),
    ],
)
def test_acknowledge_orphan_rechecks_an_unsettled_turn(
    tmp_path: Path, env: dict[str, str], change: dict[str, object], message: str
) -> None:
    run = _orphan_writer(env, tmp_path)
    temporary = paths.ensure_run_tmp_dir(run.id, env)
    commands = _core(env)
    preview = commands.orphan_close_preview(run.id)
    assert preview.refusal is None
    fresh = record.update(run, change)
    with pytest.raises(RunError, match=message):
        commands.acknowledge_orphan(preview)
    refusal = commands.orphan_close_preview(run.id).refusal
    assert refusal is not None
    with pytest.raises(RunError, match=message):
        raise refusal
    assert record.load(run.id, env) == fresh and temporary.exists()


def test_acknowledge_orphan_does_not_close_a_newer_committed_turn(
    tmp_path: Path, env: dict[str, str]
) -> None:
    run = _orphan_writer(env, tmp_path)
    commands = _core(env)
    preview = commands.orphan_close_preview(run.id)
    fresh = record.update(run, {"turn": 2, "commits": (*run.commits, "2" * 40)})
    temporary = paths.ensure_run_tmp_dir(run.id, env)
    with pytest.raises(RunError, match="changed since confirmation"):
        commands.acknowledge_orphan(preview)
    assert record.load(run.id, env) == fresh and temporary.exists()


def test_acknowledge_orphan_distinguishes_a_probe_error_from_a_missing_session(
    tmp_path: Path, env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _orphan_writer(env, tmp_path)
    commands = _core(env)
    preview = commands.orphan_close_preview(run.id)
    assert preview.refusal is None and preview.session == (core.MISSING, None)
    probe = Mock(side_effect=tmux.TmuxError("test probe failure"))
    monkeypatch.setattr(tmux, "exists", probe)
    with pytest.raises(RunError, match="cannot verify the session.*test probe failure"):
        commands.acknowledge_orphan(preview)
    probe.assert_called_once_with(run.id, env=env, strict=True)
    assert record.load(run.id, env) == run


def test_orphan_acknowledgement_refuses_an_unreadable_parent_identity(
    tmp_path: Path, env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _orphan_writer(env, tmp_path)
    assert run.parent is not None
    stat_file = processes.PROC / str(run.parent["pid"]) / "stat"
    commands = _core(env)
    confirmed = commands.orphan_close_preview(run.id)
    assert confirmed.refusal is None
    read = Path.read_text

    def unreadable(path: Path, *args: Any, **kwargs: Any) -> str:  # noqa: ANN401
        if path == stat_file:
            raise PermissionError("process identity denied")
        return read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", unreadable)
    with pytest.raises(
        RunError, match="Cannot verify parent .*process identity denied"
    ):
        commands.orphan_close_preview(run.id)
    with pytest.raises(
        RunError, match="Cannot verify parent .*process identity denied"
    ):
        commands.acknowledge_orphan(confirmed)
    assert record.load(run.id, env) == run


@pytest.mark.parametrize("retry", [False, True])
def test_orphan_cleanup_keeps_temporary_files_owned_by_a_newer_run(
    tmp_path: Path, env: dict[str, str], retry: bool
) -> None:
    run = _orphan_writer(env, tmp_path, engine="codex")
    commands = _core(env)
    preview = commands.orphan_close_preview(run.id)
    assert preview.refusal is None
    if retry:
        assert commands.acknowledge_orphan(preview) == core.OrphanCloseReport((), ())
    suffix = run.id.rsplit("-", 1)[1]
    newer_id = f"codex-20260222-000000-{suffix}"
    newer = replace(
        run,
        id=newer_id,
        folder=record.make_run_dir(newer_id, env),
        status=record.RUNNING,
        turn_state=record.SENT,
        parent=None,
    )
    record.save(newer)
    temporary = paths.ensure_run_tmp_dir(newer.id, env)
    assert temporary == paths.run_tmp_dir(run.id, env)
    newer_file = temporary / "working.txt"
    newer_file.write_text("active worker's data")
    previous = record.load(run.id, env).acknowledged_at
    warnings = commands.acknowledge_orphan(preview)
    assert len(warnings.cleanup_warnings) == 1
    assert str(temporary) in warnings.cleanup_warnings[0]
    assert "not marked for this run" in warnings.cleanup_warnings[0]
    saved = record.load(run.id, env)
    assert saved.status == record.CLOSED and saved.acknowledged_at is not None
    if retry:
        assert saved.acknowledged_at == previous
    assert newer_file.read_text() == "active worker's data"
    assert record.load(newer.id, env) == newer


def test_orphan_cleanup_retains_an_unmarked_legacy_directory(
    tmp_path: Path, env: dict[str, str]
) -> None:
    run = _orphan_writer(env, tmp_path)
    temporary = paths.run_tmp_dir(run.id, env)
    temporary.mkdir(mode=0o700)
    file = temporary / "keep"
    file.touch()
    commands = _core(env)
    report = commands.acknowledge_orphan(commands.orphan_close_preview(run.id))
    assert "cannot verify the temporary directory's owner" in report.cleanup_warnings[0]
    assert str(temporary) in report.cleanup_warnings[0]
    assert file.is_file() and record.load(run.id, env).status == record.CLOSED


def test_acknowledge_orphan_refuses_unstarted_preparation(
    tmp_path: Path, env: dict[str, str]
) -> None:
    run = _orphan_writer(env, tmp_path)
    worktree = Path(run.worktree)
    worktree.mkdir()
    prepared = worktree / "data"
    prepared.write_text("prepared files")
    fresh = record.update(
        run,
        {
            "status": record.STARTING,
            "preparation": {
                "state": "ok",
                "command": "prepare",
                "log": str(run.folder / "prepare.log"),
                "exit": 0,
                "seconds": 1.0,
                "left_behind": [str(prepared)],
            },
            "turn": 0,
            "turn_state": None,
            "commits": (),
        },
    )
    commands = _core(env)
    preview = commands.orphan_close_preview(run.id)
    assert preview.refusal is not None and "unstarted" in str(preview.refusal)
    with pytest.raises(RunError, match="unstarted"):
        commands.acknowledge_orphan(preview)
    assert record.load(run.id, env) == fresh and prepared.is_file()


@pytest.mark.parametrize("broken", [False, True])
def test_acknowledge_orphan_rechecks_result_collection(
    env: dict[str, str], tmp_path: Path, broken: bool
) -> None:
    run = _orphan_writer(env, tmp_path)
    commands = _core(env)
    preview = commands.orphan_close_preview(run.id)
    assert preview.refusal is None
    outcome = {
        "state": "done",
        "seconds": 0,
        "reason": None,
        "provider_error": False,
        "signed_out": False,
        "incomplete": None,
    }
    record.outcome_path(run, 1).write_text("broken" if broken else json.dumps(outcome))
    message = "cannot read" if broken else "still needs result collection"
    with pytest.raises(RunError, match=message):
        commands.acknowledge_orphan(preview)
    assert record.load(run.id, env) == run


def test_acknowledge_orphan_rechecks_the_idle_session(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver = _driver(env)
    run_id = _started(tmp_path, env, repo, capsys, driver=driver)
    parent = record.parent("gapcheck")
    assert parent is not None
    run = record.update(
        record.load(run_id, env), {"parent": {**parent, "start": parent["start"] + 1}}
    )
    commands = _core(env, driver)
    preview = commands.orphan_close_preview(run_id)
    assert preview.refusal is None
    assert preview.session is not None and preview.session[0] == core.LIVE
    driver.foreign = "new input"
    with pytest.raises(RunError, match="holds messages Ember did not send"):
        commands.acknowledge_orphan(preview)
    assert not driver.closed and record.load(run_id, env) == run
    driver.foreign = None
    driver.idle = engines.BUSY
    with pytest.raises(RunError, match="is busy"):
        commands.acknowledge_orphan(preview)
    driver.idle = None
    with monkeypatch.context() as patch:
        patch.setattr(driver, "close_activity", Mock(return_value=None))
        with pytest.raises(RunError, match="cannot verify the live pane"):
            commands.acknowledge_orphan(preview)
    tmux.kill(run.id, env=env)
    with pytest.raises(RunError, match="session of .* changed"):
        commands.acknowledge_orphan(preview)
    assert not driver.closed and record.load(run_id, env) == run


@pytest.fixture(params=[1, 2], ids=["opencode1", "opencode2"])
def orphan_opencode_backend(
    tmp_path: Path, env: dict[str, str], request: pytest.FixtureRequest
) -> Iterator[tuple[record.Run, OpenCodeDriver, OpenCodeServer | Server]]:
    """A settled synthetic run with its own HTTP server."""
    run = _orphan_writer(env, tmp_path, engine="opencode")
    driver = (
        OpenCode2Driver(env, poll_seconds=0.01)
        if request.param == 2
        else OpenCodeDriver(env, poll_seconds=0.01)
    )
    engine = opencode2.opencode
    record.write_private(run.folder / engine.PASSWORD_NAME, "test password")
    driver._save(run, port=engine.choose_port(), session="ses_test", sent=[])
    folder = tmp_path / "server"
    folder.mkdir()
    server = Server(run, folder) if request.param == 2 else OpenCodeServer(run, folder)
    try:
        server.start()
        assert server.process is not None
        driver._save(run, server=engine.process_identity(server.process.pid))
        yield run, driver, server
    finally:
        if server.process is not None and server.process.poll() is None:
            server.stop()


def test_orphan_acknowledgement_checks_opencode_backend_after_view_exit(
    env: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    orphan_opencode_backend: tuple[record.Run, OpenCodeDriver, OpenCodeServer | Server],
) -> None:
    run, driver, server = orphan_opencode_backend
    commands = _core(env, driver)
    v2 = isinstance(driver, OpenCode2Driver)
    activity = "active.json" if v2 else "status.json"
    monkeypatch.setattr(tmux, "exists", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(tmux, "pane_pid", lambda *_args, **_kwargs: None)
    stop = Mock(wraps=driver.close)
    monkeypatch.setattr(driver, "close", stop)

    server.write(activity, {"ses_test": {"type": "busy"}})
    busy = commands.orphan_close_preview(run.id)
    assert busy.session == (core.DEAD, None)
    assert busy.refusal is not None and "a turn is running" in str(busy.refusal)
    with monkeypatch.context() as patch:
        patch.setattr(
            opencode2.opencode, "boot_identity", Mock(side_effect=FileNotFoundError)
        )
        unknown = commands.orphan_close_preview(run.id)
        assert unknown.refusal is not None and "cannot verify" in str(unknown.refusal)

    server.write(activity, {} if v2 else {"ses_other": {"type": "idle"}})
    confirmed = commands.orphan_close_preview(run.id)
    assert confirmed.refusal is None
    server.write(activity, {"ses_other": {"type": "busy"}})
    assert driver.idle_state(run).state == engines.IDLE
    with pytest.raises(
        RunError, match="another session on the OpenCode server is active"
    ):
        commands.acknowledge_orphan(confirmed)
    busy = commands.orphan_close_preview(run.id)
    assert busy.refusal is not None and "another session" in str(busy.refusal)

    server.write(activity, [] if v2 else {"ses_other": None})
    with pytest.raises(RunError, match="cannot read the session status"):
        commands.acknowledge_orphan(confirmed)
    unknown = commands.orphan_close_preview(run.id)
    assert unknown.refusal is not None and "cannot read the session status" in str(
        unknown.refusal
    )

    server.write(activity, {"ses_test": {"type": "busy"}})
    with pytest.raises(RunError, match="a turn is running"):
        commands.acknowledge_orphan(confirmed)
    server.write(activity, {})
    message = (
        {"type": "user", "id": "msg_owner"}
        if v2
        else {"info": {"role": "user", "id": "msg_owner"}, "parts": []}
    )
    server.write("messages.json", [message])
    with pytest.raises(RunError, match="holds messages Ember did not send"):
        commands.acknowledge_orphan(confirmed)
    stop.assert_not_called()
    assert record.load(run.id, env) == run
    assert server.process is not None and server.process.poll() is None

    server.stop()
    monkeypatch.setattr(tmux, "exists", lambda *_args, **_kwargs: False)
    missing = commands.orphan_close_preview(run.id)
    assert missing.refusal is None and missing.session == (core.MISSING, None)
    assert commands.acknowledge_orphan(missing) == core.OrphanCloseReport((), ())
    stop.assert_called_once_with(run)
    assert record.load(run.id, env).status == record.CLOSED


def test_orphan_acknowledgement_refuses_live_opencode_pane_after_server_stops(
    env: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    orphan_opencode_backend: tuple[record.Run, OpenCodeDriver, OpenCodeServer | Server],
) -> None:
    run, driver, server = orphan_opencode_backend
    commands = _core(env, driver)
    monkeypatch.setattr(tmux, "exists", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(tmux, "pane_pid", lambda *_args, **_kwargs: 2**22 + 1)
    stop = Mock(side_effect=AssertionError("must leave the live pane alone"))
    monkeypatch.setattr(commands, "_stop_session", stop)
    confirmed = commands.orphan_close_preview(run.id)
    assert confirmed.refusal is None and confirmed.session == (core.LIVE, 2**22 + 1)

    server.stop()
    with pytest.raises(RunError, match="server has stopped and its pane is still live"):
        commands.acknowledge_orphan(confirmed)
    fresh = commands.orphan_close_preview(run.id)
    assert fresh.session == confirmed.session and fresh.refusal is not None
    assert "server has stopped and its pane is still live" in str(fresh.refusal)
    stop.assert_not_called()
    assert record.load(run.id, env) == run


def test_acknowledged_detached_run_reports_temporary_cleanup_once_after_save(
    tmp_path: Path, env: dict[str, str], repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commands = _core(env, quiet=True)
    assert _start(commands, repo, _brief(tmp_path, "Read\n"), read_only=True) == 0
    assert commands.last_run_id is not None
    run = record.load(commands.last_run_id, env)
    parent = record.parent("gapcheck")
    assert parent is not None
    record.update(run, {"parent": {**parent, "start": parent["start"] + 1}})
    tmux.kill(run.id, env=env)
    assert run.detached and Path(run.worktree).is_dir()
    temporary = paths.ensure_run_tmp_dir(run.id, env)
    preview = commands.orphan_close_preview(run.id)
    remove = Mock(side_effect=PermissionError("cleanup blocked"))
    with monkeypatch.context() as patch:
        patch.setattr(paths, "remove_run_tmp_dir", remove)
        assert commands.acknowledge_orphan(preview).cleanup_warnings
    remove.assert_called_once_with(run.id, env, require_owner=True)
    saved = record.load(run.id, env)
    assert saved.acknowledged_at is not None and saved.status == record.CLOSED
    assert not Path(run.worktree).exists() and temporary.exists()
    assert commands.acknowledge_orphan(preview) == core.OrphanCloseReport((), ())
    assert record.load(run.id, env) == saved and not temporary.exists()


@pytest.mark.parametrize("parent_kind", ["flow", "panel"])
def test_acknowledge_orphan_refuses_busy_parent(
    tmp_path: Path, env: dict[str, str], parent_kind: str
) -> None:
    if parent_kind == "flow":
        parent_id = _flow(env, tmp_path, "done")["id"]
        hold = flow_lock.hold
    else:
        parent_id = panel_record.new_id()
        hold = panel_record.hold
    run = _orphan_writer(env, tmp_path, parent_kind, parent_id)
    commands = _core(env)
    preview = commands.orphan_close_preview(run.id)
    assert preview.refusal is None
    with hold(parent_id, env), pytest.raises(RunError, match="parent .* is busy"):
        commands.acknowledge_orphan(preview)
    assert record.load(run.id, env) == run
    assert commands.acknowledge_orphan(preview) == core.OrphanCloseReport((), ())


def test_acknowledge_orphan_defers_to_a_reserved_flow_start(
    tmp_path: Path, env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    flow = _flow(env, tmp_path, "stopped")
    run = _orphan_writer(env, tmp_path, "flow", flow["id"])
    commands = _core(env)
    preview = commands.orphan_close_preview(run.id)
    assert preview.refusal is None
    startup = flow_record.folder(flow["id"], env) / "startup.json"
    startup.write_text(json.dumps({"at": time.time(), "after": 0}))
    hold = Mock(side_effect=AssertionError("startup owns the next lifetime lock"))
    monkeypatch.setattr(flow_lock, "hold", hold)
    with pytest.raises(RunError, match="runner for .* is starting"):
        commands.acknowledge_orphan(preview)
    hold.assert_not_called()
    assert record.load(run.id, env) == run


def test_acknowledgement_does_not_suppress_concurrent_lead_answer_startup(
    tmp_path: Path, env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    flow = _flow(env, tmp_path, "stopped")
    flow["tasks"][0]["status"] = "stopped"
    flow_record.save(flow, env)
    flow_id = flow["id"]
    run = _orphan_writer(env, tmp_path, "flow", flow_id)
    commands = _core(env)
    preview = commands.orphan_close_preview(run.id)
    assert preview.refusal is None
    closing, answering = threading.Event(), threading.Event()
    stop = commands._stop_session
    lifecycle = flow_command.lifecycle

    def pause(
        current: record.Run, *, session: tuple[str, int | None]
    ) -> tuple[str, ...]:
        assert flow_lock.live(flow_id, env)
        closing.set()
        assert answering.wait(5)
        return stop(current, session=session)

    @contextlib.contextmanager
    def observe(
        name: str, env: Mapping[str, str], *, blocking: bool = True
    ) -> Iterator[None]:
        if blocking:
            with pytest.raises(flow_lock.Busy), lifecycle(name, env, blocking=False):
                pytest.fail("the acknowledgement released lifecycle during close")
            answering.set()
        with lifecycle(name, env, blocking=blocking):
            yield
            if not blocking:
                assert not flow_lock.live(name, env)

    launch = Mock()
    monkeypatch.setattr(commands, "_stop_session", pause)
    monkeypatch.setattr(flow_command, "lifecycle", observe)
    monkeypatch.setattr(tmux, "new_session", launch)
    with ThreadPoolExecutor(max_workers=2) as pool:
        acknowledgement = pool.submit(commands.acknowledge_orphan, preview)
        assert closing.wait(5)
        answer = pool.submit(main, ["flow", "--lead", flow_id, "a", "--drop"], env=env)
        assert acknowledgement.result(timeout=5) == core.OrphanCloseReport((), ())
        assert answer.result(timeout=5) == 0
    launch.assert_called_once()
    assert launch.call_args.args == (flow_id,)
    queued = flow_record.read_answers(flow_id, env)[0]
    assert queued is not None and queued["kind"] == "drop"
    assert record.load(run.id, env).status == record.CLOSED


def test_close_ends_a_process_the_worker_detached(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    marker = tmp_path / "detached.pid"
    run_id = _started(tmp_path, env, repo, capsys, f"Task\n@detach {marker}\n")
    pid = int(marker.read_text())
    child = processes.tree(pid)
    assert processes.running(child[0])
    core_ = _core(env)
    assert core_.execute(lambda: core_.close(run_id)) == 0
    out, err = capsys.readouterr()
    assert out == f"closed {run_id}\n"
    assert err == ""
    assert not processes.running(child[0])


def test_close_refused_while_a_turn_is_collected_but_not_committed(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_id = _started(tmp_path, env, repo, capsys)
    run = record.update(record.load(run_id, env), {"turn_state": record.COLLECTED})
    Path(run.worktree, "late.txt").write_text("late\n")
    core_ = _core(env)
    assert core_.execute(lambda: core_.close(run_id)) == 75
    err = capsys.readouterr().err
    assert err.splitlines()[-1] == (
        f"next: emb run --recover {run_id} (commits the collected turn), "
        f"then emb run --close {run_id}"
    )
    assert core_.execute(lambda: core_.recover(run_id)) == 0
    assert len(record.load(run_id, env).commits) == 1
    assert core_.execute(lambda: core_.close(run_id)) == 0
    assert record.load(run_id, env).status == record.CLOSED


def test_close_refused_while_turn_runs_unless_forced(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = _start(_core(env, stall=0.01), repo, _brief(tmp_path, "Task\n@hang\n"))
    out, _ = capsys.readouterr()
    assert code == 124
    run_id = _run_id(out)
    core_ = _core(env)
    assert core_.execute(lambda: core_.close(run_id)) == 75
    err = capsys.readouterr().err
    assert err.splitlines()[-1].endswith(f"or emb run --close {run_id} --force")
    assert core_.execute(lambda: core_.close(run_id, force=True)) == 0
    assert record.load(run_id, env).status == record.CLOSED


def _status(
    env: dict[str, str], run_id: str | None, capsys: pytest.CaptureFixture[str]
) -> Any:  # noqa: ANN401
    core_ = _core(env)
    assert core_.execute(lambda: core_.status(run_id, as_json=True)) == 0
    return json.loads(capsys.readouterr().out)


def test_status_one_and_all(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_id = _started(tmp_path, env, repo, capsys)
    one = _status(env, run_id, capsys)
    assert one["id"] == run_id
    assert one["session_state"] == "live"
    assert one["status"] == "waiting"
    assert one["step"] == "close"
    assert one["next"] == f"next: emb run --close {run_id}"
    assert len(one["turns"]) == 1
    assert one["turns"][0]["turn"] == 1
    assert one["turns"][0]["exit"] == 0
    broken = paths.runs_dir(env) / "claude-broken-000000"
    broken.mkdir()
    (broken / "run.json").write_text("{")
    core_ = _core(env)
    assert core_.execute(lambda: core_.status(None, as_json=True)) == 0
    out, err = capsys.readouterr()
    listing = json.loads(out)
    assert [item["id"] for item in listing] == [run_id]
    assert listing[0]["turns"] == one["turns"]
    assert listing[0]["step"] == one["step"]
    assert listing[0]["next"] == one["next"]
    assert "skipped claude-broken-000000: run.json is not valid JSON" in err
    _core(env).close(run_id, force=True)
    capsys.readouterr()
    assert _status(env, run_id, capsys)["session_state"] == "missing"


@pytest.mark.parametrize("read_only", [False, True])
def test_status_keeps_failed_turn_before_success(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    read_only: bool,
) -> None:
    core_ = _core(env)
    assert (
        _start(
            core_,
            repo,
            _brief(tmp_path, "Task\n@provider rate limited\n"),
            read_only=read_only,
        )
        == 73
    )
    run_id = _run_id(capsys.readouterr().out)
    message = _brief(tmp_path, "@reply done\n", "next.md")
    assert core_.execute(lambda: core_.send(run_id, message)) == 0
    capsys.readouterr()
    result = _status(env, run_id, capsys)
    assert result["last_exit"] == 0
    first, second = result["turns"]
    assert first == {
        "turn": 1,
        "exit": 73,
        "state": "failed",
        "reason": "rate limited",
        "provider_kind": "outage",
        "attempts": first["attempts"],
        "provider_error": True,
        "signed_out": False,
        "incomplete": "provider error",
        "seconds": first["seconds"],
        "denied_paths": [],
    }
    assert second == {
        "turn": 2,
        "exit": 0,
        "provider_kind": None,
        "attempts": second["attempts"],
        "state": "done",
        "reason": None,
        "provider_error": False,
        "signed_out": False,
        "incomplete": None,
        "seconds": second["seconds"],
        "denied_paths": [],
    }
    assert first["seconds"] > 0
    assert second["seconds"] > 0
    assert _status(env, None, capsys)[0]["turns"] == result["turns"]


@pytest.mark.parametrize("all_runs", [False, True])
@pytest.mark.parametrize("as_json", [False, True])
@pytest.mark.parametrize("broken", [None, b"{", b"\xff", b"[]"])
def test_status_warns_about_broken_outcome(
    tmp_path: Path,
    env: dict[str, str],
    capsys: pytest.CaptureFixture[str],
    all_runs: bool,
    as_json: bool,
    broken: bytes | None,
) -> None:
    run = _bare_run(env, tmp_path, "claude", "none")
    run = replace(run, folder=record.make_run_dir(run.id, env), turn=3)
    record.save(run)
    good = {
        "state": "done",
        "reason": None,
        "provider_error": False,
        "signed_out": False,
        "incomplete": None,
    }
    for turn in (1, 3):
        record.outcome_path(run, turn).write_text(json.dumps(good))
    path = record.outcome_path(run, 2)
    if broken is not None:
        path.write_bytes(broken)
    core_ = _core(env)
    assert (
        core_.execute(
            lambda: core_.status(None if all_runs else run.id, as_json=as_json)
        )
        == 0
    )
    out, err = capsys.readouterr()
    turns = [
        {"turn": 1, "exit": None, **good, "seconds": None, "denied_paths": []},
        {"turn": 2, **dict.fromkeys(("exit", "seconds", "denied_paths", *good))},
        {"turn": 3, "exit": None, **good, "seconds": None, "denied_paths": []},
    ]
    if as_json:
        result = json.loads(out)
        assert (result[0] if all_runs else result)["turns"] == turns
    elif all_runs:
        assert run.id in out and "turn 3" in out
    else:
        shown = next(
            line.removeprefix("turns: ")
            for line in out.splitlines()
            if line.startswith("turns: ")
        )
        assert json.loads(shown) == turns
    if all_runs:
        assert err == (
            "WARNING: 1 run has a turn result that cannot be read; "
            "emb run --status <run> names the file\n"
        )
    else:
        assert len(err.splitlines()) == 1
        assert err.startswith("WARNING: ")
        assert str(path) in err


@pytest.mark.parametrize("as_json", [False, True])
@pytest.mark.parametrize("broken_runs", [0, 1, 2])
def test_status_list_counts_runs_with_read_errors(
    tmp_path: Path,
    env: dict[str, str],
    capsys: pytest.CaptureFixture[str],
    as_json: bool,
    broken_runs: int,
) -> None:
    older = dict.fromkeys(
        ("state", "reason", "provider_error", "signed_out", "incomplete")
    )
    runs = []
    for index, engine in enumerate(("claude", "codex", "opencode")):
        run = _bare_run(env, tmp_path, engine, "none")
        run = replace(run, folder=record.make_run_dir(run.id, env), turn=3)
        record.save(run)
        runs.append(run)
        for turn in range(1, 4):
            path = record.outcome_path(run, turn)
            if index < broken_runs:
                if turn == 2:
                    path.write_text("{")
                elif turn == 3:
                    path.mkdir()
            else:
                path.write_text(json.dumps(older))
    core_ = _core(env)
    assert core_.execute(lambda: core_.status(None, as_json=as_json)) == 0
    out, err = capsys.readouterr()
    if broken_runs:
        counted = "1 run has" if broken_runs == 1 else "2 runs have"
        assert err == (
            f"WARNING: {counted} a turn result that cannot be read; "
            "emb run --status <run> names the file\n"
        )
    else:
        assert err == ""
    if as_json:
        documents = {item["id"]: item for item in json.loads(out)}
        assert len(documents) == 3
        for run in runs:
            assert documents[run.id]["turns"] == record.turn_results(run)[0]
        assert documents[runs[-1].id]["turns"] == [
            {"turn": turn, "exit": None, "seconds": None, "denied_paths": [], **older}
            for turn in range(1, 4)
        ]
    else:
        assert len(out.splitlines()) == 3
        assert all(run.id in out for run in runs)


def test_status_every_run_includes_empty_turns(
    tmp_path: Path, env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert _status(env, None, capsys) == []
    for engine in ("claude", "codex"):
        run = _bare_run(env, tmp_path, engine, "none")
        record.save(replace(run, folder=record.make_run_dir(run.id, env)))
    assert [run["turns"] for run in _status(env, None, capsys)] == [[], []]


def test_status_text(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_id = _started(tmp_path, env, repo, capsys)
    core_ = _core(env)
    assert core_.execute(lambda: core_.status(None)) == 0
    assert capsys.readouterr().out == f"{run_id}  waiting  live  turn 1  Task\n"
    assert core_.execute(lambda: core_.status(run_id)) == 0
    out, err = capsys.readouterr()
    assert f"id: {run_id}\n" in out
    assert "session_state: live\n" in out
    assert "step: close\n" in out
    assert "next:" not in out and "next:" not in err


def test_codex_speed_in_dry_run_turn_and_status(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    choices.set_settings(
        {"shortlist.codex": ["gpt-5@low"], "fast.codex": ["gpt-5"]}, env=env
    )
    worker = _core(env, _driver(env, "codex"))
    brief = _brief(tmp_path, "Task")
    options = {"engine": "codex", "model": "gpt-5", "effort": "low"}
    assert _start(worker, repo, brief, dry_run=True, as_json=True, **options) == 0
    assert json.loads(capsys.readouterr().out)["speed"] == "fast"
    assert _start(worker, repo, brief, **options) == 0
    out, err = capsys.readouterr()
    run_id = _run_id(out)
    assert "codex gpt-5 · low · fast (" in err
    assert "codex gpt-5 · low · fast · " in out
    assert worker.status(run_id, as_json=True) == 0
    assert json.loads(capsys.readouterr().out)["speed"] == "fast"
    assert worker.status(run_id) == 0
    assert "speed: fast" in capsys.readouterr().out.splitlines()
    assert worker.status(None) == 0
    assert capsys.readouterr().out == f"{run_id}  waiting  live  turn 1  Task\n"


def test_run_error_carries_context() -> None:
    error = RunError(75, "busy", "close", run="r")
    assert (error.code, str(error), error.variant, error.context) == (
        75,
        "busy",
        "close",
        {"run": "r"},
    )


def test_subject_helpers() -> None:
    assert core.brief_subject("\n  \nFirst line  \nsecond") == "First line"
    assert core.brief_subject("") == ""
    assert core.commit_subject("a" * 80, 1) == "a" * 72
    assert core.commit_subject("abc", 3) == "abc (turn 3)"
    assert core.commit_subject("a" * 80, 1, "no reply") == (
        "a" * 72 + " (turn 1, incomplete: no reply)"
    )
    done = engines.TurnOutcome(engines.DONE, reply="ok")
    assert core.incomplete_reason(done) is None
    assert core.incomplete_reason(replace(done, reply="")) == "no reply"
    failed = engines.TurnOutcome(engines.FAILED, signed_out=True)
    assert core.incomplete_reason(failed) == "sign-in failure"
    assert core.first_message("r", "brief", read_only=False) == (
        "Brief from the lead for Ember run r.\n\n"
        f"{core.GIT_RULE} {core.GIT_RULE_PRECEDENCE}\n\nbrief"
    )
    assert core.first_message("r", "brief", read_only=True) == (
        "Brief from the lead for Ember run r.\n\n"
        f"{core.READ_ONLY_GIT_RULE} {core.GIT_RULE_PRECEDENCE}\n\nbrief"
    )
    assert "Ember commits your edits" in core.GIT_RULE
    assert "Change nothing in git" in core.READ_ONLY_GIT_RULE


def test_read_only_tree_ignores_source_edits_during_turn(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def edit_source(run: record.Run) -> None:
        (repo / "README.md").write_text("lead edit\n")
        (repo / "lead.txt").write_text("lead work\n")
        assert Path(run.worktree, "README.md").read_text() == "hello\n"
        assert not Path(run.worktree, "lead.txt").exists()

    driver = _driver(env, on_wait=edit_source)
    assert (
        _start(
            _core(env, driver),
            repo,
            _brief(tmp_path, "Review\n@reply fine\n"),
            read_only=True,
        )
        == 0
    )
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    assert run.last_reason is None
    assert f"read-only run {run.id} changed" not in err
    assert (repo / "README.md").read_text() == "lead edit\n"


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("dirty", [False, True])
def test_close_detached_worktree(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    force: bool,
    dirty: bool,
) -> None:
    core_ = _core(env)
    assert _start(core_, repo, _brief(tmp_path, "Review\n"), read_only=True) == 0
    run = record.load(_run_id(capsys.readouterr().out), env)
    worktree = Path(run.worktree)
    if dirty:
        (worktree / "keep.txt").write_text("worker evidence\n")
    assert core_.execute(lambda: core_.close(run.id, force=force)) == 0
    out, err = capsys.readouterr()
    assert out == f"closed {run.id}\n"
    assert record.load(run.id, env).status == record.CLOSED
    assert record.load(run.id, env).worktree == str(worktree)
    assert worktree.exists() == dirty
    listing = git(repo, "worktree", "list", "--porcelain", env=env)
    assert (str(worktree) in listing) == dirty
    if dirty:
        assert (worktree / "keep.txt").read_text() == "worker evidence\n"
        assert f"git worktree remove --force {worktree}" in err
    else:
        assert not err
    assert core_.execute(lambda: core_.close(run.id, force=True)) == 0
    assert worktree.exists() == dirty


def test_close_legacy_read_only_run_keeps_source_checkout(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    core_ = _core(env)
    assert _start(core_, repo, _brief(tmp_path, "Review\n"), read_only=True) == 0
    run = record.load(_run_id(capsys.readouterr().out), env)
    document = run.to_json()
    document.pop("detached")
    document["worktree"] = str(repo)
    (run.folder / record.RECORD_NAME).write_text(json.dumps(document))
    assert core_.execute(lambda: core_.close(run.id)) == 0
    assert (repo / "README.md").read_text() == "hello\n"


@pytest.mark.parametrize("dry_run", [False, True])
def test_read_only_start_without_commit_is_70(
    tmp_path: Path,
    env: dict[str, str],
    capsys: pytest.CaptureFixture[str],
    dry_run: bool,
) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    git(empty, "init", "-q", env=env)
    assert (
        _start(
            _core(env), empty, _brief(tmp_path, "Review\n"),
            read_only=True, dry_run=dry_run,
        )
        == 70
    )  # fmt: skip
    assert "has no commit to start from" in capsys.readouterr().err
    assert not paths.runs_dir(env).exists()


def test_close_keeps_a_commit_made_in_a_detached_worktree(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    core_ = _core(env)
    assert _start(core_, repo, _brief(tmp_path, "Review\n"), read_only=True) == 0
    saved = record.load(_run_id(capsys.readouterr().out), env)
    folder = Path(saved.worktree)
    git(folder, "commit", "-q", "--allow-empty", "-m", "worker evidence", env=env)
    assert core_.close(saved.id, force=True) == 0
    assert folder.exists()
    assert git(folder, "log", "-1", "--format=%s", env=env) == "worker evidence"
    assert f"git worktree remove --force {folder}" in capsys.readouterr().err


@pytest.mark.parametrize("waiting_ready", [False, True])
def test_wait_loops_persist_screen_changes_only(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    waiting_ready: bool,
) -> None:
    core_ = _core(env)
    assert _start(core_, repo, _brief(tmp_path, "Task\n@reply done\n")) == 0
    run_id = _run_id(capsys.readouterr().out)
    saved = record.update(record.load(run_id, env), {"last_screen_change_at": None})
    screens = [None, "first screen", "first screen", "changed screen"]
    expected = [None, None, 101.0, 101.0]
    index = 0
    now = 100.0

    class ObservedDriver(StubDriver):
        def ready(self, run: record.Run) -> bool:
            return index == len(screens)

        def wait(self, run: record.Run) -> engines.TurnOutcome:
            return engines.TurnOutcome(
                engines.DONE if index == len(screens) else engines.RUNNING
            )

    def capture(run_id: str, previous: str | None) -> str | None:
        nonlocal index, now
        assert record.load(run_id, env).last_screen_change_at == expected[index]
        now = 100.0 + index
        screen = screens[index]
        index += 1
        return screen

    monkeypatch.setattr(core_, "_screen_text", capture)
    monkeypatch.setattr(core_, "_session_state", lambda run_id: core.LIVE)
    monkeypatch.setattr(core.time, "time", lambda: now)
    monkeypatch.setattr(core.time, "sleep", lambda seconds: None)
    driver = ObservedDriver("claude", script_path(env))
    if waiting_ready:
        core_._wait_ready(saved, driver)
    else:
        assert core_._wait_turn(saved, driver).state == engines.DONE
    latest = record.load(run_id, env)
    assert latest.last_screen_change_at == 103.0
    assert latest.status == saved.status
    assert latest.turn_state == saved.turn_state


class _RetryClock:
    def __init__(self, driver: _ProviderDriver) -> None:
        self.driver = driver
        self.elapsed = 0.0
        self.on_sleep: Callable[[], None] | None = None

    def time(self) -> float:
        return time.time() + self.elapsed

    def monotonic(self) -> float:
        return time.monotonic() + self.elapsed

    def sleep(self, seconds: float) -> None:
        if not self.driver.messages:
            time.sleep(seconds)
            return
        if self.on_sleep is not None:
            self.on_sleep()
        self.elapsed += seconds


class _ProviderDriver(StubDriver):
    def __init__(self, env: dict[str, str], kinds: list[str | None]) -> None:
        super().__init__("codex", script_path(env))
        self.kinds = kinds
        self.messages: list[tuple[record.Run, str]] = []
        self.on_send: Callable[[], None] | None = None
        self.on_observe: Callable[[], None] | None = None

    def send(self, run: record.Run, text: str) -> None:
        if self.messages:
            saved = record.load_outcome(run, run.turn)
            assert len(saved["attempts"]) == len(self.messages) + 1
            pending = saved["attempts"][-1]
            assert pending["id"] and pending["sending"] and not pending["sent"]
            if self.on_send is not None:
                self.on_send()
        self.messages.append((run, text))

    def wait(self, run: record.Run) -> engines.TurnOutcome:
        if self.on_observe is not None:
            self.on_observe()
        number = len(self.messages)
        Path(run.worktree, f"part-{number}.txt").write_text(f"attempt {number}")
        kind = self.kinds[min(number - 1, len(self.kinds) - 1)]
        if kind == "done":
            return engines.TurnOutcome(engines.DONE, reply="done")
        return engines.TurnOutcome(
            engines.FAILED,
            reason="provider refused",
            provider_error=True,
            provider_kind=kind,
        )


class _RetryCrash(BaseException):
    pass


@pytest.mark.parametrize(
    ("kinds", "retries", "expected", "sends"),
    [
        (["capacity", "done"], "2", 0, 2),
        (["capacity"], "0", 73, 1),
        (["capacity"], "2", 73, 3),
        (["usage_limit"], "2", 73, 1),
        (["outage"], "2", 73, 1),
        ([None], "2", 73, 1),
    ],
)
def test_provider_retry_policy_commits_all_attempts_once(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    kinds: list[str | None],
    retries: str,
    expected: int,
    sends: int,
) -> None:
    choices.set_settings(
        {"provider.capacity_retries": retries, "provider.capacity_wait": "5"}, env=env
    )
    driver = _ProviderDriver(env, kinds)
    clock = _RetryClock(driver)
    monkeypatch.setattr(core, "time", clock)
    core_ = _core(env, driver)
    assert (
        _start(core_, repo, _brief(tmp_path, "Task"), engine="codex", model="gpt-5")
        == expected
    )
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    saved = record.load_outcome(run, 1)
    assert len(driver.messages) == sends
    assert len({text for _, text in driver.messages}) == 1
    assert {(r.model, r.effort, r.turn) for r, _ in driver.messages} == {
        (run.model, run.effort, 1)
    }
    assert len(run.commits) == 1
    assert {p.name for p in Path(run.worktree).glob("part-*.txt")} == {
        f"part-{n}.txt" for n in range(1, sends + 1)
    }
    attempts = saved["attempts"]
    assert len(attempts) == sends
    assert len({attempt["id"] for attempt in attempts}) == sends
    assert all(a["sent"] and not a["sending"] for a in attempts)
    assert [a["result"] for a in attempts] == [
        "done" if kind == "done" else "failed" for kind in (kinds * sends)[:sends]
    ]
    assert saved["seconds"] >= 5 * (sends - 1)
    assert sum(a["seconds"] for a in attempts) < saved["seconds"]
    assert err.count("at capacity; retry") == sends - 1
    for number in range(1, sends):
        assert (
            f"WARNING: codex {run.model} at capacity; retry {number} of {retries} in 5s"
        ) in err
    if expected:
        assert (kinds[-1] or "outage") in err.split("next:")[-1]


def test_recovery_keeps_pending_retry_budget_settings_and_wait_seconds(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    choices.set_settings(
        {"provider.capacity_wait": "5", "fast.codex": ["gpt-5"]}, env=env
    )
    driver = _ProviderDriver(env, ["capacity"])
    clock = _RetryClock(driver)
    monkeypatch.setattr(core, "time", clock)
    core_ = _core(env, driver)

    def crash() -> None:
        raise _RetryCrash

    clock.on_sleep = crash
    with pytest.raises(_RetryCrash):
        _start(core_, repo, _brief(tmp_path, "Task"), engine="codex", model="gpt-5")
    run = record.load(_run_id(capsys.readouterr().out), env)
    before = record.load_outcome(run, 1)
    assert len(before["attempts"]) == 2
    assert not before["attempts"][-1]["sent"]
    assert not before["attempts"][-1]["sending"]
    clock.elapsed += 40
    clock.on_sleep = None
    choices.set_settings(
        {
            "provider.capacity_retries": "0",
            "provider.capacity_wait": "600",
            "fast.codex": [],
        },
        env=env,
    )
    assert _core(env, driver).execute(lambda: _core(env, driver).recover(run.id)) == 73
    saved = record.load_outcome(run, 1)
    assert len(driver.messages) == 3
    assert all(saved_run.speed == "fast" for saved_run, _ in driver.messages)
    assert len(saved["attempts"]) == 3
    assert saved["attempts"][1]["id"] == before["attempts"][1]["id"]
    assert saved["seconds"] >= before["seconds"] + 45
    assert saved["seconds"] > sum(a["seconds"] for a in saved["attempts"]) + 44
    frozen = record.load(run.id, env)
    assert (frozen.capacity_retries, frozen.capacity_wait) == (2, 5)
    assert len(frozen.commits) == 1
    assert "retry 2 of 2 in 5s" in capsys.readouterr().err
    # Later turns keep this run's original settings too.
    driver.messages.clear()
    driver.kinds = ["capacity", "done"]
    driver.idle = engines.IDLE
    message = _brief(tmp_path, "Follow up", "follow-up.md")
    assert core_.execute(lambda: core_.send(run.id, message)) == 0
    assert len(driver.messages) == 2
    assert all(r.turn == 2 for r, _ in driver.messages)
    assert all(r.speed == "fast" for r, _ in driver.messages)
    assert [text for _, text in driver.messages] == ["Follow up", "Follow up"]
    assert record.load_outcome(run, 2)["seconds"] >= 5
    assert "retry 1 of 2 in 5s" in capsys.readouterr().err
    # The next new run reads the changed Team values.
    next_driver = _ProviderDriver(env, ["capacity"])
    monkeypatch.setattr(core, "time", _RetryClock(next_driver))
    assert (
        _start(
            _core(env, next_driver),
            repo,
            _brief(tmp_path, "Next", "next.md"),
            engine="codex",
            model="gpt-5",
        )
        == 73
    )
    next_run = record.load(_run_id(capsys.readouterr().out), env)
    assert (next_run.capacity_retries, next_run.capacity_wait) == (0, 600)
    assert next_run.speed == "standard"


@pytest.mark.parametrize("external", [False, True])
def test_interrupt_cancels_a_pending_capacity_resend(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    external: bool,
) -> None:
    driver = _ProviderDriver(env, ["capacity", "done"])
    clock = _RetryClock(driver)
    monkeypatch.setattr(core, "time", clock)
    core_ = _core(env, driver)

    def interrupt() -> None:
        if external:
            clock.on_sleep = None
            assert _core(env).interrupt(driver.messages[0][0].id) == 0
        else:
            raise KeyboardInterrupt

    clock.on_sleep = interrupt
    assert _start(
        core_, repo, _brief(tmp_path, "Task"), engine="codex", model="gpt-5"
    ) == (73 if external else 74)
    run = record.load(_run_id(capsys.readouterr().out), env)
    clock.on_sleep = None
    assert core_.execute(lambda: core_.recover(run.id)) == (0 if external else 73)
    assert len(driver.messages) == 1
    assert not record.load_outcome(run, 1)["attempts"][-1]["sent"]


@pytest.mark.parametrize("failure", ["driver", "crash", "interrupt"])
def test_uncertain_capacity_delivery_is_never_resent_on_recovery(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    failure: str,
) -> None:
    driver = _ProviderDriver(env, ["capacity", "done"])
    clock = _RetryClock(driver)
    monkeypatch.setattr(core, "time", clock)
    core_ = _core(env, driver)

    def fail() -> None:
        if failure == "crash":
            raise _RetryCrash
        if failure == "interrupt":
            raise KeyboardInterrupt
        raise engines.DriverError("transport disconnected")

    driver.on_send = fail
    if failure == "crash":
        with pytest.raises(_RetryCrash):
            _start(core_, repo, _brief(tmp_path, "Task"), engine="codex", model="gpt-5")
    else:
        assert _start(
            core_, repo, _brief(tmp_path, "Task"), engine="codex", model="gpt-5"
        ) == (74 if failure == "interrupt" else 73)
    output = capsys.readouterr()
    run = record.load(_run_id(output.out), env)
    driver.on_send = None
    assert core_.execute(lambda: core_.recover(run.id)) == 73
    error = output.err + capsys.readouterr().err
    assert "next: inspect the session" in error
    assert "delivery is uncertain" in error
    assert record.load(run.id, env).commits == ()
    assert Path(run.worktree, "part-1.txt").read_text() == "attempt 1"
    assert len(driver.messages) == 1
    saved = record.load_outcome(run, 1)
    assert saved["attempts"][-1]["sending"]
    assert not saved["attempts"][-1]["sent"]
    core.tmux.kill(run.id, env=env)
    record.update(run, {"last_reason": None})
    assert core_.execute(lambda: core_.close(run.id)) == 75
    assert "delivery is uncertain" in capsys.readouterr().err
    assert record.load(run.id, env).status == record.FAILED
    assert core_.close(run.id, force=True) == 0


def test_recovery_observes_a_confirmed_retry_without_sending_again(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    driver = _ProviderDriver(env, ["capacity", "done"])
    clock = _RetryClock(driver)
    monkeypatch.setattr(core, "time", clock)
    core_ = _core(env, driver)

    def crash() -> None:
        if len(driver.messages) == 2:
            raise _RetryCrash

    driver.on_observe = crash
    with pytest.raises(_RetryCrash):
        _start(core_, repo, _brief(tmp_path, "Task"), engine="codex", model="gpt-5")
    run = record.load(_run_id(capsys.readouterr().out), env)
    before = record.load_outcome(run, 1)
    driver.on_observe = None
    assert core_.execute(lambda: core_.recover(run.id)) == 0
    after = record.load_outcome(run, 1)
    assert after["attempts"][-1]["id"] == before["attempts"][-1]["id"]
    assert len(driver.messages) == 2
    assert after["seconds"] >= before["seconds"]
    assert after["exit"] == 0


def test_corrupt_retry_journal_does_not_reset_the_budget(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    driver = _ProviderDriver(env, ["capacity", "done"])
    clock = _RetryClock(driver)
    monkeypatch.setattr(core, "time", clock)
    core_ = _core(env, driver)

    def crash() -> None:
        raise _RetryCrash

    clock.on_sleep = crash
    with pytest.raises(_RetryCrash):
        _start(core_, repo, _brief(tmp_path, "Task"), engine="codex", model="gpt-5")
    run = record.load(_run_id(capsys.readouterr().out), env)
    path = record.outcome_path(run, 1)
    saved = json.loads(path.read_text())
    saved["attempts"][-1]["sent"] = "unknown"
    path.write_text(json.dumps(saved))
    before = path.read_bytes()
    clock.on_sleep = None
    assert core_.execute(lambda: core_.recover(run.id)) == 71
    assert path.read_bytes() == before
    assert len(driver.messages) == 1


@pytest.mark.parametrize("location", ["hidden", "ssh", "config"])
@pytest.mark.parametrize("result", ["success", "worker_failure", "commit_failure"])
def test_sandbox_denial_is_recorded_warned_and_allowed_on_next_launch(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    location: str,
    result: str,
) -> None:
    """Report denial facts and preserve the owner's explicit read setting."""
    if location == "config":
        config = Path(env["HOME"]) / ".config"
        Path(env["XDG_CONFIG_HOME"]).rename(config)
        env["XDG_CONFIG_HOME"] = str(config)
    secret = location != "hidden"
    folder = {
        "hidden": Path(env["HOME"]) / ".toolchain, version",
        "ssh": Path(env["HOME"]) / ".ssh",
        "config": Path(env["XDG_CONFIG_HOME"]) / "gh",
    }[location]
    folder.mkdir()
    monkeypatch.setattr(sandbox, "require", lambda *args, **kwargs: None)
    choices.set_settings({"sandbox.claude": "on"}, env=env)
    text = f"Permission denied: '{folder}/python'"
    command = "@fail" if result == "worker_failure" else "@reply"
    brief = _brief(tmp_path, f"Task\n@write result.txt done\n{command} {text}\n")
    if result == "commit_failure":
        hook = repo / ".git" / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
    expected = {"success": 0, "worker_failure": 71, "commit_failure": 77}[result]
    core_ = _core(env)
    assert _start(core_, repo, brief) == expected
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    item = {
        "path": str(folder),
        "reason": "secret location" if secret else "hidden",
        "allow_path": None if secret else str(folder),
    }
    assert record.load_outcome(run, 1)["denied_paths"] == [item]
    assert err.count(f"WARNING: {run.id} was denied {folder}") == 1
    assert record.load_outcome(run, 1)["exit"] == expected
    owners = [line for line in err.splitlines() if line.startswith("owner:")]
    assert len(owners) == 1
    owner = owners[0]
    assert run.owner_wait == (owner,)
    assert core_.printed_owner == {owner}
    assert run.last_exit == expected
    assert core_.step(run) == ("owner", None)
    assert "next:" not in err
    qualification = (
        "the turn finished (exit 0); read access is needed only if "
        "the worker's report says the work needed the path; "
        if expected == 0
        else ""
    )
    notice = (
        f"Overview offers no Allow reading for {folder}; it can hold credentials; "
        "folders inside $XDG_CONFIG_HOME are never offered; "
        if secret
        else ""
    )
    assert owner.startswith(
        f"owner: {notice}{qualification}Settings, Sandbox read paths; "
        "emb choices --set "
    )
    command = shlex.split(owner.rsplit("; ", 1)[1])
    key, value = command[-1].split("=", 1)
    assert key == "sandbox.read"
    assert choices.parse_value(key, value) == [str(folder)]
    reason = "secret location" if secret else "hidden"
    assert f"WARNING: {run.id} was denied {folder} ({reason})\n" in err
    assert _status(env, run.id, capsys)["turns"][0]["denied_paths"] == [item]
    # A permission change applies to the next launch, never the saved snapshot.
    choices.set_settings({"sandbox.read": [str(folder)]}, env=env)
    assert sandbox.denied_paths(text, run.sandbox_paths) == [item]
    assert core_.step(run)[0] != "owner"
    assert record.load(run.id, env).owner_wait == ()
    assert _start(core_, repo, brief) == expected
    out, err = capsys.readouterr()
    next_run = record.load(_run_id(out), env)
    assert record.load_outcome(next_run, 1)["denied_paths"] == []
    assert "was denied" not in err
    assert sandbox.denied_paths(text, next_run.sandbox_paths) == []


@pytest.mark.parametrize("source", ["read", "tracked"])
def test_diagnostic_the_worker_was_given_is_not_a_denial(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    source: str,
) -> None:
    """A denial line read from a supplied file is not recorded or held."""
    folder = Path(env["HOME"]) / ".toolchain"
    folder.mkdir()
    monkeypatch.setattr(sandbox, "require", lambda *args, **kwargs: None)
    choices.set_settings({"sandbox.claude": "on"}, env=env)
    line = f"touch: setting times of '{folder}/list': Permission denied"
    read: tuple[str, ...] = ()
    if source == "read":
        evidence = tmp_path / "evidence"
        evidence.mkdir()
        (evidence / "notes.md").write_text(f"# Notes\n\n    {line}\n")
        read = (str(evidence),)
    else:
        (repo / "notes.md").write_text(f"{line}\n")
        git(repo, "add", "notes.md", env=env)
        git(repo, "commit", "-q", "-m", "notes", env=env)
    brief = _brief(tmp_path, f"Task\n@reply {line}\n")
    core_ = _core(env)
    assert _start(core_, repo, brief, read=read) == 0
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    assert record.load_outcome(run, 1)["denied_paths"] == []
    assert "was denied" not in err
    assert "owner:" not in err
    assert run.owner_wait == ()


@pytest.mark.parametrize("when", ["before", "during"])
def test_hidden_notice_folder_needs_no_owner_answer(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    when: str,
) -> None:
    """A folder in Settings, Hidden notices is reported but holds no run."""
    folder = Path(env["HOME"]) / ".toolchain"
    folder.mkdir()
    alias = folder.with_name("alias")
    alias.symlink_to(folder, target_is_directory=True)
    monkeypatch.setattr(sandbox, "require", lambda *args, **kwargs: None)
    choices.set_settings({"sandbox.claude": "on"}, env=env)
    if when == "before":
        choices.set_settings({"sandbox.hidden_notices": [str(alias)]}, env=env)
    brief = _brief(tmp_path, f"Task\n@reply cat: {folder}/python: Permission denied\n")
    core_ = _core(env)
    assert _start(core_, repo, brief) == 0
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    item = {"path": str(folder), "reason": "hidden", "allow_path": str(folder)}
    assert record.load_outcome(run, 1)["denied_paths"] == [item]
    assert err.count(f"WARNING: {run.id} was denied {folder}") == 1
    if when == "before":
        assert "owner:" not in err
        assert run.owner_wait == ()
    else:
        assert core_.step(run)[0] == "owner"
        choices.set_settings({"sandbox.hidden_notices": [str(folder)]}, env=env)
        assert core_.step(run)[0] != "owner"
        assert record.load(run.id, env).owner_wait == ()


def test_hiding_a_child_folder_keeps_the_parent_denial_wait(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Only a hidden folder holding the denied path decides that denial."""
    folder = Path(env["HOME"]) / ".toolchain"
    (folder / "cache").mkdir(parents=True)
    monkeypatch.setattr(sandbox, "require", lambda *args, **kwargs: None)
    choices.set_settings({"sandbox.claude": "on"}, env=env)
    brief = _brief(tmp_path, f"Task\n@reply cat: {folder}/python: Permission denied\n")
    core_ = _core(env)
    assert _start(core_, repo, brief) == 0
    run = record.load(_run_id(capsys.readouterr().out), env)
    assert run.owner_denied == (str(folder.resolve()),)
    choices.set_settings({"sandbox.hidden_notices": [str(folder / "cache")]}, env=env)
    assert core_.step(run)[0] == "owner"
    assert record.load(run.id, env).owner_wait != ()


def test_hiding_a_denial_without_an_offer_ends_its_wait(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A hidden denial that offers no folder is decided by Hidden notices."""
    rc = Path(env["HOME"]) / ".toolrc"
    rc.write_text("x")
    monkeypatch.setattr(sandbox, "require", lambda *args, **kwargs: None)
    choices.set_settings({"sandbox.claude": "on"}, env=env)
    brief = _brief(tmp_path, f"Task\n@reply cat: {rc}: Permission denied\n")
    core_ = _core(env)
    assert _start(core_, repo, brief) == 0
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    assert f"owner: {rc} is hidden; no folder can be offered" in err
    assert run.owner_read == ("",)
    assert core_.step(run)[0] == "owner"
    choices.set_settings({"sandbox.hidden_notices": [str(rc)]}, env=env)
    assert core_.step(run)[0] != "owner"
    assert record.load(run.id, env).owner_wait == ()


@pytest.mark.parametrize("retry_succeeds", [False, True])
def test_denials_union_all_capacity_attempts_with_one_warning_each(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    retry_succeeds: bool,
) -> None:
    folders = [Path(env["HOME"]) / name for name in (".rustup", ".pyenv")]
    for folder in folders:
        folder.mkdir()
    choices.set_settings(
        {"sandbox.codex": "on", "provider.capacity_wait": "5"}, env=env
    )
    driver = _ProviderDriver(env, ["capacity", "done" if retry_succeeds else "outage"])
    monkeypatch.setattr(
        driver,
        "turn_output",
        lambda run: "\n".join(
            f"{folder}/bin: EACCES" for folder in folders[: len(driver.messages)]
        ),
    )
    monkeypatch.setattr(core, "time", _RetryClock(driver))
    monkeypatch.setattr(sandbox, "require", lambda *args, **kwargs: None)
    core_ = _core(env, driver)
    monkeypatch.setattr(core_, "_sandboxed", lambda spec, run, common: spec)
    assert _start(
        core_, repo, _brief(tmp_path, "Task"), engine="codex", model="gpt-5"
    ) == (0 if retry_succeeds else 73)
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    denials = record.load_outcome(run, 1)["denied_paths"]
    assert {item["path"] for item in denials} == {str(folder) for folder in folders}
    for folder in folders:
        assert err.count(f"WARNING: {run.id} was denied {folder}") == 1

    assert record.load_outcome(run, 1)["exit"] == (0 if retry_succeeds else 73)
    owners = [line for line in err.splitlines() if line.startswith("owner:")]
    assert len(owners) == len(folders)
    for owner in owners:
        if retry_succeeds:
            assert owner.startswith(
                "owner: the turn finished (exit 0); read access is needed only if "
                "the worker's report says the work needed the path; "
            )
        else:
            assert owner.startswith("owner: Settings, Sandbox read paths; ")


def test_protected_runtime_denial_has_no_settings_suggestion(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(sandbox, "require", lambda *args, **kwargs: None)
    choices.set_settings({"sandbox.claude": "on"}, env=env)
    path = Path(env["XDG_RUNTIME_DIR"]) / "socket"
    assert (
        _start(_core(env), repo, _brief(tmp_path, f"Task\n@reply {path}: EACCES")) == 0
    )
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    assert record.load_outcome(run, 1)["denied_paths"] == [
        {"path": str(path.parent), "reason": "protected", "allow_path": None}
    ]
    assert "was denied" in err and "(protected)" in err
    assert "sandbox.read=" not in err
    assert run.owner_wait == ()


@pytest.mark.parametrize("engine", ["codex", "claude", "opencode"])
def test_clean_followup_does_not_reuse_denial_left_in_pane(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    engine: str,
) -> None:
    folder = Path(env["HOME"]) / ".toolchain"
    folder.mkdir()
    pane = [""]
    error = f"cat: {folder}/python: Permission denied"

    def observed(run: record.Run) -> None:
        pane[0] = (
            f"old heading\n{error}\ndone"
            if run.turn == 1
            else f"{error}\ndone\nfollow-up succeeded"
        )

    driver = _driver(env, engine, on_wait=observed)
    monkeypatch.setattr(driver, "screen", lambda run: pane[0])
    monkeypatch.setattr(sandbox, "require", lambda *args, **kwargs: None)
    choices.set_settings({f"sandbox.{engine}": "on"}, env=env)
    core_ = _core(env, driver)
    monkeypatch.setattr(core_, "_sandboxed", lambda spec, run, common: spec)
    assert (
        _start(
            core_,
            repo,
            _brief(tmp_path, "Task\n@reply done"),
            engine=engine,
            model="model",
        )
        == 0
    )
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    assert len(record.load_outcome(run, 1)["denied_paths"]) == 1
    assert f"was denied {folder}" in err
    # A new Core simulates collection in a fresh command process. The persisted
    # pre-delivery pane boundary excludes old diagnostics even after scrolling.
    following = _core(env, driver)
    message = _brief(tmp_path, "Follow up\n@reply success", "follow-up.md")
    assert following.execute(lambda: following.send(run.id, message)) == 0
    _, err = capsys.readouterr()
    assert record.load_outcome(record.load(run.id, env), 2)["denied_paths"] == []
    assert "was denied" not in err
    assert "owner: Settings" not in err
    # A repeated denial in the actual turn transcript is still a new occurrence.
    monkeypatch.setattr(
        driver, "turn_output", lambda run: error if run.turn == 3 else ""
    )
    assert following.execute(lambda: following.send(run.id, message)) == 0
    _, err = capsys.readouterr()
    assert len(record.load_outcome(record.load(run.id, env), 3)["denied_paths"]) == 1
    assert err.count(f"was denied {folder}") == 1


def test_pane_denial_union_across_retries_does_not_leak_to_next_attempt(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = Path(env["HOME"]) / ".toolchain"
    folder.mkdir()
    driver = _ProviderDriver(env, ["capacity", "done"])
    pane = [""]
    driver.on_observe = lambda: pane.__setitem__(
        0, f"{folder}/python: EACCES\nattempt {len(driver.messages)}"
    )
    monkeypatch.setattr(driver, "screen", lambda run: pane[0])
    monkeypatch.setattr(core, "time", _RetryClock(driver))
    monkeypatch.setattr(sandbox, "require", lambda *args, **kwargs: None)
    choices.set_settings(
        {"sandbox.codex": "on", "provider.capacity_wait": "5"}, env=env
    )
    core_ = _core(env, driver)
    monkeypatch.setattr(core_, "_sandboxed", lambda spec, run, common: spec)
    assert (
        _start(core_, repo, _brief(tmp_path, "Task"), engine="codex", model="gpt-5")
        == 0
    )
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    assert len(record.load_outcome(run, 1)["denied_paths"]) == 1
    assert err.count(f"was denied {folder}") == 1


def test_recovery_keeps_pre_delivery_pane_boundary(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = Path(env["HOME"]) / ".toolchain"
    folder.mkdir()
    pane = [""]
    driver = _driver(
        env, on_wait=lambda run: pane.__setitem__(0, f"{folder}/python: EACCES")
    )
    monkeypatch.setattr(driver, "screen", lambda run: pane[0])
    monkeypatch.setattr(sandbox, "require", lambda *args, **kwargs: None)
    choices.set_settings({"sandbox.claude": "on"}, env=env)
    core_ = _core(env, driver)
    assert _start(core_, repo, _brief(tmp_path, "Task\n@reply done")) == 0
    run = record.load(_run_id(capsys.readouterr().out), env)
    followup = _core(env, driver, stall=0.003)
    assert (
        followup.execute(
            lambda: followup.send(
                run.id, _brief(tmp_path, "@hang\n@reply clean", "followup.md")
            )
        )
        == 124
    )
    capsys.readouterr()
    driver.out(run).joinpath("release").touch()
    recovered = _core(env, driver)
    assert recovered.execute(lambda: recovered.recover(run.id)) == 0
    _, err = capsys.readouterr()
    assert "was denied" not in err
    assert record.load_outcome(record.load(run.id, env), 2)["denied_paths"] == []


@pytest.mark.parametrize("spelling", ["relative", "absolute", "home"])
def test_run_reports_only_fully_stated_denial_paths(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    spelling: str,
) -> None:
    folder = Path(env["HOME"]) / ".toolchain"
    folder.mkdir()
    name = {
        "relative": "../.toolchain/python",
        "absolute": str(folder / "python"),
        "home": "~/.toolchain/python",
    }[spelling]
    diagnostic = f"cat: {name}: Permission denied"
    driver = _driver(env)
    monkeypatch.setattr(driver, "turn_output", lambda run: diagnostic)
    monkeypatch.setattr(sandbox, "require", lambda *args, **kwargs: None)
    choices.set_settings({"sandbox.claude": "on"}, env=env)
    assert (
        _start(_core(env, driver), repo, _brief(tmp_path, f"Task\n@reply {diagnostic}"))
        == 0
    )
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    denied = record.load_outcome(run, 1)["denied_paths"]
    if spelling == "relative":
        assert denied == []
        assert "was denied" not in err
        assert "owner: Settings" not in err
    else:
        assert denied == [
            {"path": str(folder), "reason": "hidden", "allow_path": str(folder)}
        ]
        assert err.count(f"was denied {folder}") == 1


def test_absolute_denial_in_reply_pane_and_structured_output_is_reported_once(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = Path(env["HOME"]) / ".toolchain"
    folder.mkdir()
    alias = Path(env["HOME"]) / "toolchain-alias"
    alias.symlink_to(folder, target_is_directory=True)
    pane = [""]
    diagnostic = f"cat: {folder}/python: Permission denied"
    driver = _driver(env, on_wait=lambda run: pane.__setitem__(0, diagnostic))
    monkeypatch.setattr(driver, "screen", lambda run: pane[0])
    monkeypatch.setattr(
        driver,
        "turn_output",
        lambda run: json.dumps({"output": f"{alias}/python: EACCES"}),
    )
    monkeypatch.setattr(sandbox, "require", lambda *args, **kwargs: None)
    choices.set_settings({"sandbox.claude": "on"}, env=env)
    assert (
        _start(_core(env, driver), repo, _brief(tmp_path, f"Task\n@reply {diagnostic}"))
        == 0
    )
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    assert record.load_outcome(run, 1)["denied_paths"] == [
        {"path": str(folder), "reason": "hidden", "allow_path": str(folder)}
    ]
    assert err.count(f"WARNING: {run.id} was denied ") == 1


@pytest.mark.parametrize("source", ["structured", "extracted"])
def test_structured_path_first_diagnostic_is_recorded_and_warned(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    source: str,
) -> None:
    from ember.engines.diagnostics import output_text

    folder = Path(env["HOME"]) / ".tools"
    folder.mkdir()
    structured = {"output": f"{folder}: Permission denied"}
    text = json.dumps(structured) if source == "structured" else output_text(structured)
    driver = _driver(env)
    monkeypatch.setattr(driver, "turn_output", lambda run: text)
    monkeypatch.setattr(sandbox, "require", lambda *args, **kwargs: None)
    choices.set_settings({"sandbox.claude": "on"}, env=env)
    assert _start(_core(env, driver), repo, _brief(tmp_path, "Task\n@reply done")) == 0
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    assert record.load_outcome(run, 1)["denied_paths"] == [
        {"path": str(folder), "reason": "hidden", "allow_path": str(folder)}
    ]
    assert err.count(f"WARNING: {run.id} was denied {folder}") == 1


@pytest.mark.parametrize("reverse", [False, True])
def test_denial_reason_is_merged_across_sources_before_warning(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    reverse: bool,
) -> None:
    folder = Path(env["HOME"]) / ".docker"
    folder.mkdir()
    secret = folder / "config.json"
    secret.touch()
    diagnostics = [f"{folder}: Permission denied", f"{secret}: Permission denied"]
    if reverse:
        diagnostics.reverse()
    driver = _driver(env)
    monkeypatch.setattr(driver, "turn_output", lambda run: diagnostics[1])
    monkeypatch.setattr(sandbox, "require", lambda *args, **kwargs: None)
    choices.set_settings({"sandbox.claude": "on"}, env=env)
    assert (
        _start(
            _core(env, driver), repo, _brief(tmp_path, f"Task\n@reply {diagnostics[0]}")
        )
        == 0
    )
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    assert record.load_outcome(run, 1)["denied_paths"] == [
        {"path": str(folder), "reason": "secret location", "allow_path": None}
    ]
    assert err.count(f"WARNING: {run.id} was denied {folder} (secret location)") == 1


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        ("hidden", "secret location", "secret location"),
        ("secret location", "hidden", "secret location"),
        ("hidden", "protected", "protected"),
        ("protected", "hidden", "protected"),
        ("secret location", "protected", "protected"),
        ("protected", "secret location", "protected"),
    ],
)
def test_denial_accumulation_keeps_strongest_reason_across_attempts(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    first: str,
    second: str,
    expected: str,
) -> None:
    folder = Path(env["HOME"]) / ".docker"
    folder.mkdir()
    secret = folder / "config.json"
    secret.touch()
    runtime = folder / "runtime"
    runtime.mkdir(mode=0o700)
    env["XDG_RUNTIME_DIR"] = str(runtime)
    names = {
        "hidden": folder,
        "secret location": secret,
        "protected": runtime / "socket",
    }
    driver = _ProviderDriver(env, ["capacity", "done"])
    observed: list[str] = []

    def transcript(run: record.Run) -> str:
        kind = first if len(driver.messages) == 1 else second
        observed.append(kind)
        return f"{names[kind]}: Permission denied"

    monkeypatch.setattr(driver, "turn_output", transcript)
    monkeypatch.setattr(core, "time", _RetryClock(driver))
    monkeypatch.setattr(sandbox, "require", lambda *args, **kwargs: None)
    choices.set_settings(
        {"sandbox.codex": "on", "provider.capacity_wait": "5"}, env=env
    )
    core_ = _core(env, driver)
    monkeypatch.setattr(core_, "_sandboxed", lambda spec, run, common: spec)
    assert (
        _start(core_, repo, _brief(tmp_path, "Task"), engine="codex", model="gpt-5")
        == 0
    )
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    assert list(dict.fromkeys(observed)) == [first, second]
    assert len(driver.messages) == 2
    assert record.load_outcome(run, 1)["denied_paths"] == [
        {"path": str(folder), "reason": expected, "allow_path": None}
    ]
    assert err.count(f"WARNING: {run.id} was denied {folder}") == 1


def test_forced_close_keeps_detached_worktree_while_command_holds_lock(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    core_ = _core(env)
    assert _start(core_, repo, _brief(tmp_path, "Review\n"), read_only=True) == 0
    saved = record.load(_run_id(capsys.readouterr().out), env)
    with core_._turn_lock(saved.id):
        assert core_.close(saved.id, force=True) == 0
    assert Path(saved.worktree).exists()
    assert record.load(saved.id, env).status == record.CLOSED
    assert "another emb run command" in capsys.readouterr().err
    assert core_.close(saved.id) == 0
    assert not Path(saved.worktree).exists()


@pytest.mark.parametrize("command", ["gapcheck", "panel"])
def test_start_records_the_parent_and_status_reports_an_orphan(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    command: str,
) -> None:
    parent = record.parent(command)
    assert parent is not None
    code = _start(_core(env), repo, _brief(tmp_path, "Task\n"), parent=parent)
    assert code == 0
    run_id = _run_id(capsys.readouterr().out)
    one = _status(env, run_id, capsys)
    assert one["parent"] == parent and one["orphaned"] is False
    assert one["step"] == "parent" and one["next"] is None
    run = record.load(run_id, env)
    record.save(replace(run, parent={**parent, "start": parent["start"] + 1}))
    core_ = _core(env)
    assert core_.execute(lambda: core_.status(run_id, as_json=True)) == 0
    out, err = capsys.readouterr()
    assert json.loads(out)["orphaned"] is True
    assert json.loads(out)["waiting_for_flow"] is None
    assert f"WARNING: run {run_id} is orphaned: emb {command} ended" in err
    assert err.splitlines()[-1] == (
        f"next: emb run --recover {run_id}, then emb run --close {run_id}"
    )
    _core(env).close(run_id, force=True)


@pytest.mark.parametrize(
    ("state", "warning", "next_line"),
    [
        (
            record.ParentState(
                record.PARENT_RESUME,
                "flow",
                "flow-20260101-120000-abcdef",
                "failed",
                1.0,
                ended=True,
            ),
            " is waiting for flow flow-20260101-120000-abcdef to resume (failed ",
            "next: emb flow --resume flow-20260101-120000-abcdef",
        ),
        (
            record.ParentState(
                record.PARENT_UNKNOWN,
                "panel",
                "panel-20260101-120000-abcdef",
                error="panel.json is not valid JSON",
            ),
            ": cannot read its parent panel panel-20260101-120000-abcdef: "
            "panel.json is not valid JSON",
            "next: emb panel --status panel-20260101-120000-abcdef",
        ),
    ],
)
def test_status_names_the_parent_that_holds_the_run(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    state: record.ParentState,
    warning: str,
    next_line: str,
) -> None:
    started = record.parent(state.command or "flow", state.id)
    assert started is not None
    parent = {**started, "start": 1}
    code = _start(_core(env), repo, _brief(tmp_path, "Task\n"), parent=parent)
    assert code == 0
    run_id = _run_id(capsys.readouterr().out)
    monkeypatch.setattr(record, "parent_state", lambda run, proc_locks=None: state)
    one = _status(env, run_id, capsys)
    assert one["orphaned"] is False and one["waiting_for_flow"] is None
    assert one["parent_state"]["state"] == state.state
    assert one["parent_state"]["error"] == state.error
    core_ = _core(env)
    assert core_.execute(lambda: core_.status(run_id)) == 0
    out, err = capsys.readouterr()
    assert f"WARNING: run {run_id}{warning}" in err
    assert err.splitlines()[-1] == next_line
    assert "emb run --close" not in err
    if state.state == record.PARENT_RESUME:
        assert "status: waiting for flow" in out
    _core(env).close(run_id, force=True)


def test_a_run_started_by_emb_run_has_no_parent(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_id = _started(tmp_path, env, repo, capsys)
    one = _status(env, run_id, capsys)
    assert one["parent"] is None and one["orphaned"] is False
    _core(env).close(run_id, force=True)


@pytest.mark.parametrize("engine", ["codex", "claude"])
@pytest.mark.parametrize(
    "name, reason", [(".profile", "startup file"), (".toolrc", "hidden")]
)
def test_home_file_denial_is_recorded_without_read_suggestion(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    engine: str,
    name: str,
    reason: str,
) -> None:
    file = Path(env["HOME"]) / name
    file.touch()
    monkeypatch.setattr(sandbox, "require", lambda *args, **kwargs: None)
    choices.set_settings({f"sandbox.{engine}": "on"}, env=env)
    brief = _brief(tmp_path, f"Task\n@reply bash: {file}: Permission denied\n")
    monkeypatch.setattr(Core, "_sandboxed", lambda self, spec, run, common: spec)
    core_ = _core(env, _driver(env, engine))
    assert _start(core_, repo, brief, engine=engine, model="test") == 0
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    item = {"path": str(file), "reason": reason, "allow_path": None}
    assert run.sandbox == ("codex" if engine == "codex" else "bubblewrap")
    assert record.load_outcome(run, 1)["denied_paths"] == [item]
    assert _status(env, run.id, capsys)["turns"][0]["denied_paths"] == [item]
    assert core_.status(run.id) == 0
    status_out, _ = capsys.readouterr()
    assert json.dumps(item) in status_out
    assert f"was denied {file}" in err
    assert "sandbox.read" not in err
    assert "Settings, Sandbox read paths" not in err
    if reason == "startup file":
        assert "(startup file)" in err
        assert "owner:" not in err
    else:
        assert f"owner: {file} is hidden" in err
        assert (
            "no folder can be offered because each folder that holds it "
            "also holds private files" in err
        )


@pytest.mark.parametrize("failure", ["refused", "absent", "unreadable"])
def test_opencode_failed_send_stops_server_and_client_and_keeps_worktree(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    folder = tmp_path / "server"
    folder.mkdir()
    (folder / "view-hang").write_text("true")
    if failure == "refused":
        (folder / "prompt-code").write_text("400")
    else:
        (folder / "prompt-hang").write_text("true")
    if failure == "unreadable":
        (folder / "messages-code").write_text("500")
    binary = Path(env["PATH"].split(os.pathsep)[0]) / "opencode"
    binary.write_text(f"#!{sys.executable}\n" + STUB_SERVER)
    binary.chmod(0o755)
    for name, target in (
        ("sh", "/bin/sh"),
        ("python3", sys.executable),
        ("sleep", "/bin/sleep"),
    ):
        (binary.parent / name).symlink_to(target)
    monkeypatch.setattr(opencode2, "PROMPT_TIMEOUT", 0.05)
    monkeypatch.setattr(opencode2, "DELIVERY_TIMEOUT", 0.1)
    children: list[processes.Process] = []

    class FailingStart(OpenCode2Driver):
        def command(self, run: record.Run, first_message: str) -> LaunchSpec:
            spec = super().command(run, first_message)
            return replace(
                spec,
                env={
                    **spec.env,
                    "STUB_FOLDER": str(folder),
                    "STUB_STATE": str(run.folder / opencode2.opencode.STATE_NAME),
                },
            )

        def ready(self, run: record.Run) -> bool:
            if not super().ready(run) or not (folder / "view.json").exists():
                return False
            pid = core.tmux.pane_pid(run.id, env=env)
            assert pid is not None
            children.extend(processes.tree(pid))
            return True

    driver = FailingStart(env, poll_seconds=0.01, stop_seconds=1)
    core_ = _core(env, driver)
    assert (
        _start(
            core_,
            repo,
            _brief(tmp_path, "Review\n"),
            engine="opencode",
            model="openrouter/test",
            read_only=True,
        )
        == 71
    )
    out, err = capsys.readouterr()
    saved = record.load(_run_id(out), env)
    assert saved.status == record.FAILED
    assert saved.turn_state == record.SENT
    assert Path(saved.worktree).is_dir()
    assert children and not any(processes.running(child) for child in children)
    assert driver._server_state(saved) == opencode2.DOWN
    assert not core.tmux.exists(saved.id, env=env)
    requests = [
        json.loads(line)
        for line in (folder / "requests.jsonl").read_text().splitlines()
    ]
    assert sum(request["path"].endswith("/prompt") for request in requests) == 1
    assert driver._state(saved)["turns"]["1"]
    if failure != "refused":
        assert "delivery is uncertain" in err
        assert "message was not resent" in err
    assert core_.close(saved.id) == 0
    assert record.load(saved.id, env).status == record.CLOSED
    assert not Path(saved.worktree).exists()


def test_uncertain_followup_keeps_new_turn_pending(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    class Uncertain(StubDriver):
        def send(self, run: record.Run, text: str) -> None:
            if run.turn > 1:
                raise DeliveryUncertainError("OpenCode message delivery is uncertain")
            super().send(run, text)

    driver = Uncertain("opencode", script_path(env))
    core_ = _core(env, driver)
    assert (
        _start(core_, repo, _brief(tmp_path, "Task\n"), engine="opencode", model="a/b")
        == 0
    )
    saved = record.load(_run_id(capsys.readouterr().out), env)
    message = _brief(tmp_path, "Next\n", "next.md")
    assert core_.execute(lambda: core_.send(saved.id, message)) == 71
    err = capsys.readouterr().err
    assert "delivery is uncertain" in err
    assert "the message was not sent" not in err
    saved = record.load(saved.id, env)
    assert saved.turn == 2 and saved.turn_state == record.SENT
    assert core_.execute(lambda: core_.send(saved.id, message)) == 75
    assert Path(saved.worktree).is_dir()


@pytest.mark.parametrize("parent", [False, True])
@pytest.mark.parametrize("closed", [False, True])
def test_answered_clears_wait_and_records_time(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    parent: bool,
    closed: bool,
) -> None:
    core_ = _core(env)
    assert _start(core_, repo, _brief(tmp_path, "Task\n")) == 0
    run = record.load(_run_id(capsys.readouterr().out), env)
    if parent:
        run = record.update(run, {"parent": record.parent("flow", "flow-test")})
    run = core_._wait_owner(run, "owner: install tmux")
    assert bool(run.owner_wait) is not parent
    if closed:
        run = record.update(run, {"status": record.CLOSED})
    assert core_.answered(run.id) == 0
    answered = record.load(run.id, env)
    assert answered.owner_wait == ()
    assert (answered.answered_at is None) is parent
    assert core_.step(answered)[0] != "owner"
    assert core_.answered(run.id) == 0
    assert record.load(run.id, env).answered_at == answered.answered_at


def test_owner_wait_cleared_when_later_turn_is_sent(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    core_ = _core(env)
    assert _start(core_, repo, _brief(tmp_path, "Task\n")) == 0
    run = record.load(_run_id(capsys.readouterr().out), env)
    core_._wait_owner(run, "owner: install tmux")
    original = core_._turn

    def collect(
        pending: record.Run, driver: Driver, started: float, window: str | None
    ) -> int:
        assert pending.turn == 2
        current = record.load(pending.id, env)
        assert current.owner_wait == current.owner_read == ()
        assert current.answered_at is None
        return original(pending, driver, started, window)

    monkeypatch.setattr(core_, "_turn", collect)
    message = _brief(tmp_path, "Continue\n", "message.md")
    assert core_.execute(lambda: core_.send(run.id, message)) == 0
    current = record.load(run.id, env)
    assert current.turn == 2 and current.owner_wait == ()
    assert core_.step(current)[0] != "owner"


def test_all_denial_reads_required_and_non_denial_needs_answer(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    core_ = _core(env)
    assert _start(core_, repo, _brief(tmp_path, "Task\n")) == 0
    run = record.load(_run_id(capsys.readouterr().out), env)
    folders = [tmp_path / "one", tmp_path / "two"]
    for folder in folders:
        folder.mkdir()
        run = core_._wait_owner(run, f"owner: allow {folder}", str(folder))
    choices.set_settings({"sandbox.read": [str(folders[0])]}, env=env)
    assert core_.step(run) == ("owner", None)
    run = core_._wait_owner(run, "owner: repair database")
    choices.set_settings({"sandbox.read": [str(p) for p in folders]}, env=env)
    assert core_.step(run) == ("owner", None)
    assert core_.answered(run.id) == 0
    assert core_.step(record.load(run.id, env))[0] != "owner"


@pytest.mark.parametrize("code", [exits.INTERRUPTED, exits.STALLED])
@pytest.mark.parametrize("allowed", [False, True])
def test_sent_turn_keeps_recovery_guidance_after_owner_wait(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    code: int,
    allowed: bool,
) -> None:
    """A new turn's wait and recovery are independent of the earlier denial."""
    from ember.cli import main

    folder = Path(env["HOME"]) / ".toolchain"
    folder.mkdir()
    monkeypatch.setattr(sandbox, "require", lambda *args, **kwargs: None)
    choices.set_settings({"sandbox.claude": "on"}, env=env)
    core_ = _core(env)
    brief = _brief(tmp_path, f"Task\n@reply Permission denied: '{folder}/python'\n")
    assert _start(core_, repo, brief) == 0
    run = record.load(_run_id(capsys.readouterr().out), env)
    assert run.owner_wait and run.owner_read == (str(folder),)
    if allowed:
        choices.set_settings({"sandbox.read": [str(folder)]}, env=env)
    observed: list[dict[str, Any]] = []

    def wait(pending: record.Run) -> None:
        """Inspect the sent turn before its wait ends or is interrupted."""
        if not observed:
            assert pending.turn == 2 and pending.turn_state == record.SENT
            assert main(["run", "--status", run.id, "--json"], env=env) == 0
            captured = capsys.readouterr()
            document = json.loads(captured.out)
            assert document["step"] == "running"
            assert document["next"] == f"next: emb run --status {run.id}"
            assert document["owner_wait"] == document["owner_read"] == []
            assert document["answered_at"] is None
            assert captured.err == document["next"] + "\n"
            observed.append(document)
        if code == exits.INTERRUPTED:
            raise KeyboardInterrupt

    followup = _core(env, _driver(env, on_wait=wait), stall=0.01)
    message = _brief(tmp_path, "Continue\n@hang\n", "correction.md")
    assert followup.execute(lambda: followup.send(run.id, message)) == code
    captured = capsys.readouterr()
    assert observed
    assert captured.err.splitlines()[-1] == exits.line(code, run=run.id)
    assert "owner:" not in captured.err
    for session, step in ((core.LIVE, "running"), (core.MISSING, "recover")):
        monkeypatch.setattr(
            Core, "_session_state", lambda self, run_id, state=session: state
        )
        assert main(["run", "--status", run.id, "--json"], env=env) == 0
        captured = capsys.readouterr()
        document = json.loads(captured.out)
        assert document["step"] == step
        option = "status" if step == "running" else "recover"
        assert document["next"] == f"next: emb run --{option} {run.id}"
        assert captured.err == document["next"] + "\n"


@pytest.mark.parametrize(
    ("failure", "code"),
    [(engines.DriverError("paste failed"), 71), (KeyboardInterrupt(), 74)],
)
@pytest.mark.parametrize("allowed", [False, True])
def test_failed_delivery_restores_only_unresolved_owner_wait(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    failure: BaseException,
    code: int,
    allowed: bool,
) -> None:
    """Error guidance notices read access granted without an intervening status."""
    driver = _SendFails("claude", script_path(env))
    core_ = _core(env, driver)
    assert _start(core_, repo, _brief(tmp_path, "Task\n")) == 0
    run = record.load(_run_id(capsys.readouterr().out), env)
    folder = tmp_path / "toolchain"
    folder.mkdir()
    run = core_._wait_owner(run, f"owner: allow {folder}", str(folder))
    if allowed:
        choices.set_settings({"sandbox.read": [str(folder)]}, env=env)
    driver.failure = failure
    message = _brief(tmp_path, "Continue\n", "correction.md")
    assert core_.execute(lambda: core_.send(run.id, message)) == code
    captured = capsys.readouterr()
    current = record.load(run.id, env)
    assert current.turn == run.turn and current.turn_state == run.turn_state
    assert current.owner_wait == (() if allowed else run.owner_wait)
    assert current.owner_read == (() if allowed else run.owner_read)
    assert current.answered_at == run.answered_at
    if allowed:
        assert captured.err.splitlines()[-1] == exits.line(code, "send", run=run.id)
    else:
        assert "next:" not in captured.err


@pytest.mark.parametrize("read_only", [False, True])
@pytest.mark.parametrize("command", [None, "", "printf 'ready\\n'"])
def test_preparation_before_admission_and_session(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    read_only: bool,
    command: str | None,
) -> None:
    if command is not None:
        choices.set_settings({"worktree.prepare": {str(repo): command}}, env=env)
    seen = []

    def admit(run: record.Run) -> None:
        assert Path(run.worktree).is_dir()
        assert not session_folder(tmp_path, run.id).exists()
        assert run.turn == 0
        if command:
            assert run.preparation is not None
            assert run.preparation["state"] == "ok"
            assert run.preparation["exit"] == 0
            assert run.preparation["pid"] > 1
            assert run.preparation["start"] > 0
            log = Path(run.preparation["log"])
            assert log.read_text() == "ready\n"
            assert stat.S_IMODE(log.stat().st_mode) == 0o600
        else:
            assert run.preparation is None
            assert "preparation" not in run.to_json()
            assert "start_argv" not in run.to_json()
            assert not (run.folder / "prepare.log").exists()
        seen.append(run.id)

    core_ = _core(env, admit=admit)
    options = StartOptions(
        "claude", str(repo), _brief(tmp_path, "Task"), read_only=read_only
    )
    assert core_.execute(lambda: core_.start(options)) == 0
    run_id = _run_id(capsys.readouterr().out)
    assert seen == [run_id]
    assert session_folder(tmp_path, run_id).exists()


@pytest.mark.parametrize("read_only", [False, True])
@pytest.mark.parametrize(
    ("command", "message"),
    [("echo broken >&2; exit 12", "exited 12"), (": > stray", "stray")],
)
def test_preparation_failure_keeps_tree_until_close(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    read_only: bool,
    command: str,
    message: str,
) -> None:
    choices.set_settings({"worktree.prepare": {str(repo): command}}, env=env)
    core_ = _core(env)
    assert _start(core_, repo, _brief(tmp_path, "Task"), read_only=read_only) == 79
    output = capsys.readouterr()
    run_id = _run_id(output.out)
    run = record.load(run_id, env)
    assert run.status == record.FAILED and run.turn == 0
    assert run.turn_state is None and run.last_exit == 79
    assert run.preparation is not None and run.preparation["state"] == "failed"
    assert message in output.err
    assert str(run.folder / "prepare.log") in output.err
    assert Path(run.worktree).exists()
    assert not session_folder(tmp_path, run_id).exists()
    next_line = core_.step(run, core.MISSING)[1]
    assert next_line is not None and next_line in output.err
    with pytest.raises(RunError, match="unstarted"):
        core_.close_settled(run_id)
    assert Path(run.worktree).exists() and record.load(run_id, env) == run
    assert core_.execute(lambda: core_.close(run_id)) == 0
    assert not Path(run.worktree).exists()
    assert record.load(run_id, env).status == record.CLOSED
    if run.branch:
        assert git(repo, "rev-parse", run.branch, env=env) == run.base


def test_preparation_retry_saves_brief_and_options(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    choices.set_settings({"worktree.prepare": {str(repo): "exit 1"}}, env=env)
    choices.claim("prep-claim", env=env)
    brief = _brief(tmp_path, "Saved task\n", "brief with spaces.md")
    core_ = _core(env, quiet=True, stall=3)
    assert (
        _start(
            core_,
            repo,
            brief,
            model="sonnet",
            effort="high",
            read_only=True,
            read=(str(tmp_path),),
            trailers=("Reviewed-By: Lead",),
            claim="prep-claim",
            window=True,
        )
        == 79
    )
    output = capsys.readouterr()
    run = record.load(_run_id(output.out), env)
    Path(brief).unlink()
    argv = list(run.start_argv)
    assert argv[:2] == ["emb", "run"]
    assert argv[argv.index("--task-file") + 1] == str(run.folder / record.BRIEF_NAME)
    saved = (run.folder / record.BRIEF_NAME).read_text()
    assert saved.startswith("Saved task\n\n## Sources to read\n")
    assert f"- {tmp_path}" in saved.splitlines()
    for flag, value in (
        ("--engine", "claude"),
        ("--dir", str(repo)),
        ("--model", "sonnet"),
        ("--effort", "high"),
        ("--read", str(tmp_path)),
        ("--trailer", "Reviewed-By: Lead"),
        ("--claim", "prep-claim"),
        ("--retry-of", run.id),
        ("--stall", "3.0"),
    ):
        assert argv[argv.index(flag) + 1] == value
    assert all(flag in argv for flag in ("--window", "--read-only", "--quiet"))
    assert shlex.join(argv) in output.err


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("policy", ["auto", "ask", "fixed", "same-pair"])
def test_automatic_preparation_retry_reapplies_current_team_policy(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    legacy: bool,
    policy: str,
) -> None:
    env.update(CLAUDECODE="1", CLAUDE_CODE_SESSION_ID="session")
    claim = "prep-claim"
    choices.set_settings(
        {
            "single.writer": "auto",
            "routing.pool": {"claude:opus": {"scores": {}}},
            "worktree.prepare": {str(repo): "exit 1"},
        },
        env=env,
    )
    choices.claim(claim, env=env)
    claude, codex = _driver(env), _driver(env, "codex")
    _use_cli_drivers(monkeypatch, claude, codex)
    brief = _brief(tmp_path, "Saved task\n", "brief with spaces.md")
    start = [
        "run", "--engine", "claude", "--dir", str(repo), "--task-file", brief,
        "--claim", claim, "--model", "opus", "--effort", "high",
    ]  # fmt: skip
    announce = ["--dry-run", "--announce", "The model covers the writer task"]
    assert main([*start, *announce], env=env) == exits.OK
    _publish_claude_notice(tmp_path, env, capsys.readouterr().out)

    prepare = Core._prepare

    def prepare_with_origin(
        self: Core, run: record.Run, command: str, stop: threading.Event | None
    ) -> record.Run:
        assert record.load(run.id, env).selection_origin == record.SELECTION_AUTO
        return prepare(self, run, command, stop)

    with monkeypatch.context() as patch:
        patch.setattr(Core, "_prepare", prepare_with_origin)
        assert main(start, env=env) == exits.PREPARATION_FAILED
    out, err = capsys.readouterr()
    failed = record.load(_run_id(out), env)
    retry = _next_start(err)
    assert tuple(retry) == failed.start_argv[1:]
    assert retry[retry.index("--retry-of") + 1] == failed.id
    assert not announcements.pending(claim, env)
    assert not claude.commands and not codex.commands
    if legacy:
        index = retry.index("--retry-of")
        del retry[index : index + 2]
        record.save(replace(failed, selection_origin=None, start_argv=("emb", *retry)))
    assert main(["run", "--close", failed.id], env=env) == exits.OK
    capsys.readouterr()
    choices.set_settings(
        {
            "worktree.prepare": {str(repo): "true"},
            "single.writer": {"fixed": "codex:gpt-5", "same-pair": "claude:opus"}.get(
                policy, policy
            ),
        },
        env=env,
    )

    if policy == "same-pair" and legacy:
        assert main(retry, env=env) == exits.OK
        assert claude.commands[0][0].effort == "high"
        return
    assert main(retry, env=env) == exits.REFUSED
    out, err = capsys.readouterr()
    assert not out and not claude.commands and not codex.commands
    expected = ("claude", "opus", "high")
    if policy == "auto":
        assert "no published announcement" in err
        assert main([*retry, *announce], env=env) == exits.OK
        _publish_claude_notice(tmp_path, env, capsys.readouterr().out)
    elif policy == "ask":
        assert "ask the owner to choose the worker" in err
        assert main([*retry, "--dry-run"], env=env) == exits.REFUSED
        capsys.readouterr()
        retry = [*_with_arg(retry, "--model", "sonnet"), "--owner-choice"]
        expected = ("claude", "sonnet", "high")
        assert main([*retry, "--dry-run"], env=env) == exits.OK
        assert "sonnet · high" in capsys.readouterr().out
    else:
        preview = shlex.split(err.splitlines()[-1].removeprefix("next: emb "))
        engine = "codex" if policy == "fixed" else "claude"
        if policy == "fixed":
            expected = ("codex", "gpt-5", "high")
        assert preview[preview.index("--engine") + 1] == engine
        assert preview[preview.index("--retry-of") + 1] == failed.id
        assert "--model" not in preview and "--effort" not in preview
        assert main(preview, env=env) == exits.OK
        assert f"{expected[0]} {expected[1]} · {expected[2]}" in capsys.readouterr().out
        retry = [arg for arg in preview if arg != "--dry-run"]

    assert main(retry, env=env) == exits.OK
    ((started, _),) = claude.commands + codex.commands
    assert (started.engine, started.model, started.effort) == expected
    if policy == "auto":
        assert main(retry, env=env) == exits.REFUSED
        assert "no published announcement" in capsys.readouterr().err
    if policy == "fixed":
        # An unrelated explicit start is not a legacy retry, even for this claim.
        assert main(start, env=env) == exits.OK
        assert claude.commands[0][0].model == "opus"


@pytest.mark.parametrize("read_only", [False, True])
def test_fixed_preparation_retry_keeps_its_saved_effort_override(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    read_only: bool,
) -> None:
    role = "single.reviewer" if read_only else "single.writer"
    choices.set_settings(
        {
            role: "claude:opus",
            "shortlist.claude": ["opus@high", "sonnet@low"],
            "worktree.prepare": {str(repo): "exit 1"},
        },
        env=env,
    )
    choices.claim("prep-claim", env=env)
    worker = _driver(env)
    _use_cli_drivers(monkeypatch, worker)
    assert _start(
        _core(env, worker), repo, _brief(tmp_path, "Task\n"),
        claim="prep-claim", read_only=read_only, effort="low",
    ) == exits.PREPARATION_FAILED  # fmt: skip
    out, err = capsys.readouterr()
    failed = record.load(_run_id(out), env)
    retry = _next_start(err)
    assert failed.turn == 0 and failed.selection_origin == record.SELECTION_DIRECT
    assert failed.model == "opus" and failed.effort == "low"
    assert "--model" not in retry
    assert retry[retry.index("--effort") + 1] == "low"
    assert retry[retry.index("--retry-of") + 1] == failed.id

    choices.set_settings({"worktree.prepare": {str(repo): "true"}}, env=env)
    assert main(_with_arg(retry, "--effort", "medium"), env=env) == exits.REFUSED
    assert "now uses the fixed Team worker" in capsys.readouterr().err
    for unverified in (
        replace(failed, selection_origin=None),
        replace(failed, start_argv=()),
    ):
        record.save(unverified)
        assert main(retry, env=env) == exits.REFUSED
        assert "now uses the fixed Team worker" in capsys.readouterr().err
    record.save(failed)
    for selection, message in (
        ("claude:sonnet", "now uses the fixed Team worker"),
        ("ask", "now asks the owner to choose"),
    ):
        choices.set_settings({role: selection}, env=env)
        assert main(retry, env=env) == exits.REFUSED
        assert message in capsys.readouterr().err
    assert not worker.commands

    choices.set_settings({role: "claude:opus"}, env=env)
    assert main(retry, env=env) == exits.OK
    ((started, _),) = worker.commands
    assert started.read_only == read_only
    assert (started.engine, started.model, started.effort) == ("claude", "opus", "low")


def test_owner_choice_retry_keeps_its_explicit_worker_under_ask(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    choices.set_settings({"worktree.prepare": {str(repo): "exit 1"}}, env=env)
    choices.claim("prep-claim", env=env)
    worker = _driver(env)
    _use_cli_drivers(monkeypatch, worker)
    assert main([
        "run", "--engine", "claude", "--model", "sonnet", "--effort", "low",
        "--owner-choice", "--claim", "prep-claim", "--dir", str(repo),
        "--task-file", _brief(tmp_path, "Task\n"),
    ], env=env) == exits.PREPARATION_FAILED  # fmt: skip
    out, err = capsys.readouterr()
    failed = record.load(_run_id(out), env)
    assert failed.selection_origin == record.SELECTION_OWNER
    choices.set_settings({"single.writer": "ask", "worktree.prepare": {}}, env=env)
    retry = _next_start(err)
    assert "--owner-choice" in retry
    assert main(retry, env=env) == exits.OK
    assert (worker.commands[0][0].model, worker.commands[0][0].effort) == (
        "sonnet",
        "low",
    )


def test_named_preparation_retry_requires_matching_failed_record(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    choices.set_settings({"worktree.prepare": {str(repo): "exit 1"}}, env=env)
    choices.claim("prep-claim", env=env)
    choices.claim("other-claim", env=env)
    worker = _driver(env)
    _use_cli_drivers(monkeypatch, worker)
    brief = _brief(tmp_path, "Task\n")
    assert (
        _start(_core(env), repo, brief, claim="prep-claim") == exits.PREPARATION_FAILED
    )
    out, err = capsys.readouterr()
    failed = record.load(_run_id(out), env)
    retry = _next_start(err)
    choices.set_settings({"worktree.prepare": {}}, env=env)
    assert main(["run", "--status", failed.id, "--retry-of", failed.id], env=env) == 64
    assert "--retry-of cannot be used with --status" in capsys.readouterr().err
    missing = str(tmp_path / "missing.md")
    assert main(_with_arg(retry, "--task-file", missing), env=env) == exits.REFUSED
    err = capsys.readouterr().err
    assert f"cannot read {missing}" in err
    assert f"next: emb run --status {failed.id}" in err
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", "--detach", str(linked), env=env)
    for invalid in (
        _with_arg(retry, "--retry-of", "missing-run"),
        _with_arg(retry, "--task-file", brief),
        _with_arg(retry, "--claim", "other-claim"),
        _with_arg(retry, "--dir", str(linked)),
        [*retry, "--read-only"],
    ):
        assert main(invalid, env=env) == exits.REFUSED
        assert "next: emb run --status" in capsys.readouterr().err
    record.save(replace(failed, last_exit=exits.ENGINE_FAILED))
    assert main(retry, env=env) == exits.REFUSED
    assert "failed preparation" in capsys.readouterr().err
    assert not worker.commands
    assert [run.id for run in record.list_runs(env)[0]] == [failed.id]


def test_preparation_lookup_error_refuses_before_artifacts(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from ember import prepare

    def unavailable(*args: object, **kwargs: object) -> None:
        raise prepare.PreparationError("cannot inspect /missing-checkout")

    monkeypatch.setattr(prepare, "lookup", unavailable)
    assert _start(_core(env), repo, _brief(tmp_path, "Task")) == 69
    output = capsys.readouterr()
    assert "cannot inspect /missing-checkout" in output.err
    assert "run " not in output.out
    assert not record.list_runs(env)[0]


def test_preparation_admission_refusal_starts_no_session(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    choices.set_settings({"worktree.prepare": {str(repo): "true"}}, env=env)
    core_ = _core(env)

    def refuse(run: record.Run) -> None:
        assert run.preparation is not None and run.preparation["state"] == "ok"
        raise RunError(79, "parent halted admission", run=run.id)

    options = StartOptions("claude", str(repo), _brief(tmp_path, "Task"))
    core_.admit = refuse
    assert core_.execute(lambda: core_.start(options)) == 79
    run = record.load(_run_id(capsys.readouterr().out), env)
    assert run.status == record.FAILED and run.turn == 0
    assert not session_folder(tmp_path, run.id).exists()


def test_send_and_recover_never_prepare(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from ember import prepare

    choices.set_settings({"worktree.prepare": {str(repo): "true"}}, env=env)
    core_ = _core(env)
    assert _start(core_, repo, _brief(tmp_path, "Task")) == 0
    run_id = _run_id(capsys.readouterr().out)

    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("send or recover reached preparation")

    monkeypatch.setattr(prepare, "lookup", forbidden)
    monkeypatch.setattr(prepare, "run", forbidden)
    assert core_.execute(lambda: core_.send(run_id, _brief(tmp_path, "Again"))) == 0
    assert core_.execute(lambda: core_.recover(run_id)) == 0


@pytest.mark.parametrize("failure", ["timeout", "cancel", "shutdown", "exception"])
def test_preparation_interruption_records_failure_and_ends_group(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    failure: str,
) -> None:
    import signal

    from ember import prepare

    choices.set_settings({"worktree.prepare": {str(repo): "/bin/sleep 60"}}, env=env)
    original = prepare.run
    stopped = threading.Event()
    groups = []

    def run_prepare(*args: Any, **kwargs: Any) -> prepare.Result:  # noqa: ANN401
        original_started = kwargs["started"]

        def started(pid: int, start: int) -> None:
            original_started(pid, start)
            groups.append(pid)
            saved = record.list_runs(env)[0][0]
            assert saved.preparation is not None
            assert saved.preparation["state"] == "running"
            assert (saved.preparation["pid"], saved.preparation["start"]) == (
                pid,
                start,
            )
            assert not session_folder(tmp_path, saved.id).exists()
            if failure == "cancel":
                stopped.set()
            elif failure == "shutdown":
                os.kill(os.getpid(), signal.SIGTERM)
            elif failure == "exception":
                raise OSError("cannot persist preparation identity")

        kwargs.update(started=started, timeout=0.05)
        return original(*args, **kwargs)

    monkeypatch.setattr(prepare, "run", run_prepare)
    core_ = _core(env)
    options = StartOptions("claude", str(repo), _brief(tmp_path, "Task"))
    core_.prepare_stop = stopped
    assert core_.execute(lambda: core_.start(options)) == 79
    run = record.load(_run_id(capsys.readouterr().out), env)
    assert run.preparation is not None
    expected = {
        "timeout": "timeout",
        "cancel": "interrupted",
        "shutdown": "interrupted",
        "exception": "failed",
    }[failure]
    assert run.preparation["state"] == expected
    assert groups and prepare.start_ticks(groups[0]) is None
    assert not session_folder(tmp_path, run.id).exists()
    assert Path(run.worktree).exists()


@pytest.mark.parametrize("force", [False, True])
def test_close_ends_recorded_preparation_group(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    force: bool,
) -> None:
    from ember import prepare

    choices.set_settings({"worktree.prepare": {str(repo): "exit 1"}}, env=env)
    core_ = _core(env)
    assert _start(core_, repo, _brief(tmp_path, "Task")) == 79
    run = record.load(_run_id(capsys.readouterr().out), env)
    with subprocess.Popen(["sleep", "60"], start_new_session=True) as process:
        try:
            ticks = prepare.start_ticks(process.pid)
            assert ticks is not None
            record.update(
                run,
                {
                    "preparation": {
                        "state": "running",
                        "command": "sleep 60",
                        "log": str(run.folder / "prepare.log"),
                        "pid": process.pid,
                        "start": ticks,
                    }
                },
            )
            assert core_.execute(lambda: core_.close(run.id, force=force)) == 0
            assert process.wait(timeout=5) == -9
            assert not Path(run.worktree).exists()
        finally:
            process.kill()


@pytest.mark.parametrize("kind", ["editing", "read-only", "gapcheck"])
@pytest.mark.parametrize("command", ["true", "exit 1"])
def test_start_holds_command_lock_from_record_creation_through_admission(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    command: str,
) -> None:
    choices.set_settings({"worktree.prepare": {str(repo): command}}, env=env)
    original = record.save
    observed = []
    admitted = []

    def locked(run: record.Run) -> None:
        with pytest.raises(RunError) as error, _core(env)._turn_lock(run.id):
            pytest.fail("start released its command lock")
        assert error.value.code == 75

    def save(run: record.Run) -> None:
        exists = (run.folder / record.RECORD_NAME).exists()
        if not exists or record.load(run.id, env).status == record.STARTING:
            locked(run)
        if not exists:
            observed.append(run.id)
        original(run)

    def admit(run: record.Run) -> None:
        locked(run)
        admitted.append(run.id)

    monkeypatch.setattr(record, "save", save)
    core_ = _core(env, admit=admit)
    code = _start(
        core_,
        repo,
        _brief(tmp_path, "Task"),
        read_only=kind != "editing",
        parent=record.parent("gapcheck") if kind == "gapcheck" else None,
    )
    assert code == (0 if command == "true" else 79)
    assert len(observed) == 1
    assert admitted == (observed if code == 0 else [])
    with _core(env)._turn_lock(observed[0]):
        pass


@pytest.mark.parametrize("kind", ["editing", "read-only", "gapcheck"])
@pytest.mark.parametrize("force", [False, True])
def test_close_fails_abandoned_start_and_ends_its_preparation(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    kind: str,
    force: bool,
) -> None:
    from ember import prepare

    choices.set_settings({"worktree.prepare": {str(repo): "exit 1"}}, env=env)
    core_ = _core(env)
    assert (
        _start(
            core_,
            repo,
            _brief(tmp_path, "Task"),
            read_only=kind != "editing",
            parent=record.parent("gapcheck") if kind == "gapcheck" else None,
        )
        == 79
    )
    run = record.load(_run_id(capsys.readouterr().out), env)
    with subprocess.Popen(["/bin/sleep", "60"], start_new_session=True) as process:
        try:
            ticks = prepare.start_ticks(process.pid)
            assert ticks is not None
            record.update(
                run,
                {
                    "status": record.STARTING,
                    "last_exit": None,
                    "preparation": {
                        "state": "running",
                        "command": "/bin/sleep 60",
                        "log": str(run.folder / "prepare.log"),
                        "pid": process.pid,
                        "start": ticks,
                    },
                },
            )
            assert core_.execute(lambda: core_.close(run.id, force=force)) == 0
            assert process.wait(timeout=5) == -9
            closed = record.load(run.id, env)
            assert closed.status == record.CLOSED and closed.last_exit == 79
            assert "abandoned" in (closed.last_reason or "")
            assert "preparation" in (closed.last_reason or "")
            assert not Path(run.worktree).exists()
        finally:
            process.kill()


@pytest.mark.parametrize("force", [False, True])
def test_close_leaves_a_locked_start_and_its_preparation_alone(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    force: bool,
) -> None:
    from ember import prepare

    choices.set_settings({"worktree.prepare": {str(repo): "exit 1"}}, env=env)
    core_ = _core(env)
    assert _start(core_, repo, _brief(tmp_path, "Task")) == 79
    run = record.load(_run_id(capsys.readouterr().out), env)
    with subprocess.Popen(["/bin/sleep", "60"], start_new_session=True) as process:
        try:
            ticks = prepare.start_ticks(process.pid)
            assert ticks is not None
            record.update(
                run,
                {
                    "status": record.STARTING,
                    "preparation": {
                        "state": "running",
                        "command": "/bin/sleep 60",
                        "log": str(run.folder / "prepare.log"),
                        "pid": process.pid,
                        "start": ticks,
                    },
                },
            )
            before = (run.folder / record.RECORD_NAME).read_bytes()
            with _core(env)._turn_lock(run.id):
                assert core_.execute(lambda: core_.close(run.id, force=force)) == 75
            assert process.poll() is None
            assert (run.folder / record.RECORD_NAME).read_bytes() == before
            assert Path(run.worktree).is_dir()
        finally:
            process.kill()


@pytest.mark.parametrize("statvfs_error", [False, True], ids=["at-minimum", "error"])
def test_codex_runs_create_distinct_temporary_folders_before_launch(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    run_tmp_volume_reader: Callable[..., paths.RunTmpVolume | None],
    statvfs_error: bool,
) -> None:
    choices.set_settings({"sandbox.codex": "on"}, env=env)
    monkeypatch.setattr(paths, "run_tmp_volume", run_tmp_volume_reader)
    statvfs = Mock(
        return_value=Mock(
            f_files=100_000, f_favail=50_000, f_bavail=65_536, f_frsize=4096
        ),
        side_effect=OSError("volume unavailable") if statvfs_error else None,
    )
    monkeypatch.setattr(os, "statvfs", statvfs)
    monkeypatch.setattr(sandbox, "require", lambda engine, env=None: None)
    folders: list[Path] = []
    runs: list[record.Run] = []
    core_ = _core(env, _driver(env, "codex"))

    def inspect(spec: LaunchSpec, run: record.Run, common: Path) -> LaunchSpec:
        folder = paths.run_tmp_dir(run.id, env)
        assert folder.is_dir()
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700
        folders.append(folder)
        runs.append(run)
        return spec

    # The stub engine runs directly; generated permission options are checked
    # by test_sandbox_permissions_allow_detached_review_builds.
    monkeypatch.setattr(core_, "_sandboxed", inspect)
    brief = _brief(tmp_path, "Task\n")
    for read_only in (False, True):
        assert (
            _start(
                core_, repo, brief, engine="codex", model="gpt-5", read_only=read_only
            )
            == 0
        ), capsys.readouterr().err
    assert len(set(folders)) == 2
    for run, folder in zip(runs, folders, strict=True):
        outside = tmp_path / f"outside-{run.id}"
        outside.mkdir()
        (outside / "keep").write_text("keep")
        (folder / "link").symlink_to(outside, target_is_directory=True)
        (folder / "temporary").write_text("remove")
        assert core_.close(run.id) == 0
        assert not folder.exists()
        # Closing also succeeds when the temporary folder is already gone.
        assert core_.close(run.id) == 0
        assert (outside / "keep").read_text() == "keep"
        assert Path(run.worktree).exists() is not run.read_only
        # A repeated close also clears a leftover folder.
        paths.ensure_run_tmp_dir(run.id, env)
        assert core_.close(run.id) == 0
        assert not folder.exists()


@pytest.mark.parametrize("read_only", [False, True])
def test_codex_off_creates_no_temporary_folder_and_closes_if_missing(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    read_only: bool,
) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("unsandboxed Codex reached temporary folder setup")

    monkeypatch.setattr(paths, "run_tmp_volume", forbidden)
    monkeypatch.setattr(paths, "ensure_run_tmp_dir", forbidden)
    core_ = _core(env, _driver(env, "codex"))
    assert _start(
        core_, repo, _brief(tmp_path, "Task\n"), engine="codex", model="gpt-5",
        read_only=read_only,
    ) == 0, capsys.readouterr().err  # fmt: skip
    run = record.load(core_.last_run_id or "", env)
    assert not list(paths.RUN_TMP_ROOT.iterdir())
    assert "TMPDIR" not in (run.folder / core.LAUNCH_NAME).read_text()
    assert core_.close(run.id) == 0
    assert not list(paths.RUN_TMP_ROOT.iterdir())


@pytest.mark.parametrize(
    ("files", "free_inodes", "free_mib", "inode_message"),
    [
        (100_000, 49_999, 512, "49,999 free inodes"),
        (100_000, 80_000, 255, "80,000 free inodes"),
        (100_000, 0, 512, "0 free inodes"),
        (0, 0, 255, "free inode count unavailable"),
    ],
)
def test_codex_low_temporary_volume_refuses_start_before_setup(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    run_tmp_volume_reader: Callable[..., paths.RunTmpVolume | None],
    files: int,
    free_inodes: int,
    free_mib: int,
    inode_message: str,
) -> None:
    choices.set_settings({"sandbox.codex": "on"}, env=env)
    monkeypatch.setattr(paths, "run_tmp_volume", run_tmp_volume_reader)
    volume = Mock(
        f_files=files, f_favail=free_inodes, f_bavail=free_mib * 256, f_frsize=4096
    )
    monkeypatch.setattr(os, "statvfs", Mock(return_value=volume))
    branches = git(repo, "branch", "--list", env=env)
    worktrees = git(repo, "worktree", "list", "--porcelain", env=env)
    driver = _driver(env, "codex")
    assert (
        _start(
            _core(env, driver),
            repo,
            _brief(tmp_path, "Task\n"),
            engine="codex",
            model="gpt-5",
        )
        == exits.UNAVAILABLE
    )
    out, err = capsys.readouterr()
    assert not out
    assert f"{paths.RUN_TMP_ROOT} has {free_mib} MiB free ({inode_message}," in err
    assert "minimum 50,000 inodes where reported and 256 MiB" in err
    assert f"owner: free files or space on {paths.RUN_TMP_ROOT}" in err.splitlines()
    assert not list(paths.RUN_TMP_ROOT.iterdir())
    assert not paths.runs_dir(env).exists()
    assert not paths.worktrees_dir(env).exists()
    assert git(repo, "branch", "--list", env=env) == branches
    assert git(repo, "worktree", "list", "--porcelain", env=env) == worktrees
    assert not driver.commands


@pytest.mark.parametrize("read_only", [False, True])
def test_codex_temporary_folder_creation_failure_is_69(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    read_only: bool,
) -> None:
    choices.set_settings({"sandbox.codex": "on"}, env=env)
    monkeypatch.setattr(sandbox, "require", lambda engine, env=None: None)
    parent = paths.RUN_TMP_ROOT
    parent.rmdir()
    parent.write_text("not a folder")
    driver = _driver(env, "codex")
    assert _start(
        _core(env, driver), repo, _brief(tmp_path, "Task\n"), engine="codex",
        model="gpt-5", read_only=read_only,
    ) == 69  # fmt: skip
    assert "cannot create the run's temporary folder" in capsys.readouterr().err
    assert not driver.commands
    assert not paths.worktrees_dir(env).exists()


@pytest.mark.parametrize("read_only", [False, True])
@pytest.mark.parametrize("kind", ["folder", "symlink", "dangling", "loop"])
def test_codex_existing_temporary_entry_refuses_start_without_setup(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    read_only: bool,
    kind: str,
) -> None:
    choices.set_settings({"sandbox.codex": "on"}, env=env)
    ident = "codex-20260101-000000-aabbcc"
    monkeypatch.setattr(record, "new_id", lambda engine: ident)
    folder = paths.run_tmp_dir(ident, env)
    target = tmp_path / "outside"
    target.mkdir()
    (target / "keep").write_text("keep")
    if kind == "folder":
        folder.mkdir(mode=0o755)
        (folder / "keep").write_text("keep")
    elif kind == "loop":
        folder.symlink_to(folder)
    else:
        folder.symlink_to(target if kind == "symlink" else target / "missing")
    driver = _driver(env, "codex")
    assert (
        _start(
            _core(env, driver),
            repo,
            _brief(tmp_path, "Task\n"),
            engine="codex",
            model="gpt-5",
            read_only=read_only,
        )
        == 69
    )
    assert str(folder) in capsys.readouterr().err
    assert not driver.commands
    assert not record.run_dir(ident, env).exists()
    assert not paths.worktrees_dir(env).exists()
    assert not paths.worker_cache_dir(env).exists()
    assert (target / "keep").read_text() == "keep"
    if kind == "folder":
        assert stat.S_IMODE(folder.stat().st_mode) == 0o755
        assert (folder / "keep").read_text() == "keep"
    else:
        assert folder.is_symlink()


@pytest.fixture
def scope_runner(env: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> Path:
    """Enable scopes with a launcher that execs the pane command in place."""
    monkeypatch.setattr(core.scopes, "available", lambda env=None: True)
    binary = script_path(env).parent / "systemd-run"
    binary.write_text(
        "#!/bin/sh\n"
        'printf "%s\\n" "$@" >> "$SCOPE_LOG"\n'
        'if [ "$SCOPE_FAIL" = yes ]; then exit 1; fi\n'
        'while [ "$1" != -- ]; do shift; done\n'
        "shift\n"
        'exec "$@"\n'
    )
    binary.chmod(0o755)
    env["SCOPE_LOG"] = str(binary.parent / "scope.log")
    return Path(env["SCOPE_LOG"])


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("paste", [False, True])
def test_run_starts_in_scope_and_closes_it(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    scope_runner: Path,
    paste: bool,
    force: bool,
) -> None:
    ended = []
    monkeypatch.setattr(
        core.scopes, "end", lambda run_id, **kwargs: ended.append(run_id) or []
    )
    driver = _driver(env, paste=paste)
    core_ = _core(env, driver)
    assert _start(core_, repo, _brief(tmp_path, "Task\n")) == 0
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    assert run.scoped
    assert "detached processes may outlive" not in err
    assert scope_runner.read_text().splitlines() == [
        "--user",
        "--scope",
        "--quiet",
        "--collect",
        "--unit",
        core.scopes.unit(run.id),
        "--",
        "/bin/sh",
        str(run.folder / core.LAUNCH_NAME),
    ]
    command = json.loads((session_folder(tmp_path, run.id) / "command").read_text())
    assert command["cwd"] == run.worktree
    assert command["env"]["STUB_ENGINE"] == "claude"
    assert core_.close(run.id, force=force) == 0
    assert ended == [run.id]


def test_scope_creation_failure_does_not_launch_worker_or_fall_back(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    scope_runner: Path,
) -> None:
    env["SCOPE_FAIL"] = "yes"
    ended = []

    def end(run_id: str, **kwargs: object) -> list[int]:
        ended.append(run_id)
        raise core.scopes.ScopeError("cleanup failed")

    monkeypatch.setattr(core.scopes, "end", end)
    core_ = _core(env)
    assert _start(core_, repo, _brief(tmp_path, "Task\n")) == exits.ENGINE_FAILED
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    assert run.scoped and run.last_start_failure and run.status == record.FAILED
    assert "cannot start the scope" in err
    assert "cleanup failed" not in err
    assert "detached processes may outlive" not in err
    assert not (run.folder / "stub").exists()
    assert not session_folder(tmp_path, run.id).exists()
    assert scope_runner.read_text().splitlines().count("--scope") == 1
    assert ended == [run.id]


@pytest.mark.parametrize("force", [False, True])
def test_scope_close_failure_warns_and_still_ends_tree_and_removes_worktree(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    scope_runner: Path,
    force: bool,
) -> None:
    marker = tmp_path / "detached.pid"
    core_ = _core(env)
    assert (
        _start(
            core_, repo, _brief(tmp_path, f"Task\n@detach {marker}\n"), read_only=True
        )
        == 0
    )
    run = record.load(_run_id(capsys.readouterr().out), env)
    child = processes.tree(int(marker.read_text()))[0]
    temporary = paths.ensure_run_tmp_dir(run.id, env)
    (temporary / "worker-file").write_text("temporary")

    def end(run_id: str, **kwargs: object) -> list[int]:
        assert run_id == run.id
        raise core.scopes.ScopeError("permission denied")

    monkeypatch.setattr(core.scopes, "end", end)
    assert core_.close(run.id, force=force) == 0
    out, err = capsys.readouterr()
    assert out == f"closed {run.id}\n"
    assert err.startswith("WARNING:")
    assert f"systemctl --user kill {core.scopes.unit(run.id)}" in err
    assert not processes.running(child)
    assert record.load(run.id, env).status == record.CLOSED
    assert not Path(run.worktree).exists()
    assert not temporary.exists()


@pytest.mark.parametrize("legacy", [False, True])
def test_fallback_warns_once_at_start_and_closes_without_scope_commands(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    legacy: bool,
) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("tree-only run tried to end a scope")

    monkeypatch.setattr(core.scopes, "end", forbidden)
    core_ = _core(env)
    assert _start(core_, repo, _brief(tmp_path, "Task\n")) == 0
    out, err = capsys.readouterr()
    assert [
        line for line in err.splitlines() if "detached processes may outlive" in line
    ] == [
        "WARNING: no usable systemd user session; "
        "detached processes may outlive the run"
    ]
    run = record.load(_run_id(out), env)
    assert not run.scoped
    if legacy:
        document = run.to_json()
        document.pop("scoped")
        (run.folder / record.RECORD_NAME).write_text(json.dumps(document))
    assert core_.close(run.id) == 0
    assert capsys.readouterr().err == ""


def test_scope_survivors_use_existing_close_report(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    scope_runner: Path,
) -> None:
    monkeypatch.setattr(core.scopes, "end", lambda run_id, **kwargs: [123, 456])
    core_ = _core(env)
    assert _start(core_, repo, _brief(tmp_path, "Task\n")) == 0
    run_id = _run_id(capsys.readouterr().out)
    assert core_.close(run_id) == 0
    assert capsys.readouterr().err == (
        f"emb run: {run_id}: processes still running after SIGKILL: 123, 456\n"
    )


class _WaitingDriver(_ProviderDriver):
    """Each attempt kind `wait:<kind>` holds its turn open in a provider wait."""

    message = "Selected model is at capacity. Please try a different model."

    def __init__(
        self,
        env: dict[str, str],
        kinds: list[str | None],
        *,
        clears_after: int | None = None,
        obeys: bool = True,
    ) -> None:
        super().__init__(env, kinds)
        self.clears_after = clears_after
        self.obeys = obeys
        self.interrupted: list[int] = []
        self.observed = 0
        self.seen: list[dict[str, Any]] = []

    def _kind(self) -> str | None:
        return self.kinds[min(len(self.messages) - 1, len(self.kinds) - 1)]

    def _waits(self) -> bool:
        kind = self._kind()
        return (
            kind is not None
            and kind.startswith("wait:")
            and len(self.messages) not in self.interrupted
            and (self.clears_after is None or self.observed <= self.clears_after)
        )

    def wait(self, run: record.Run) -> engines.TurnOutcome:
        kind = self._kind()
        if kind is None or not kind.startswith("wait:"):
            return super().wait(run)
        self.observed += 1
        if self._waits() or (not self.obeys and self.clears_after is None):
            return engines.TurnOutcome(engines.RUNNING)
        if self.clears_after is not None:
            return engines.TurnOutcome(engines.DONE, reply="done")
        return engines.TurnOutcome(engines.DONE)

    def provider_wait(self, screen: str) -> engines.ProviderWait | None:
        if not self.messages or not self._waits():
            return None
        return engines.ProviderWait(
            (self._kind() or "").removeprefix("wait:"), self.message
        )

    def interrupt(self, run: record.Run) -> None:
        self.seen.append(record.load_outcome(run, run.turn))
        assert record.provider_wait(run) == self.seen[-1]["waiting"]
        self.interrupted.append(len(self.messages))


def _waiting_start(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    driver: _WaitingDriver,
    retries: str = "2",
) -> int:
    choices.set_settings(
        {"provider.capacity_retries": retries, "provider.capacity_wait": "5"}, env=env
    )
    monkeypatch.setattr(core, "time", _RetryClock(driver))
    return _start(
        _core(env, driver), repo, _brief(tmp_path, "Task"), engine="codex", model="m"
    )


def test_a_capacity_wait_in_an_open_turn_is_interrupted_and_resent(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver = _WaitingDriver(env, ["wait:capacity", "done"])
    assert _waiting_start(tmp_path, env, repo, monkeypatch, driver) == 0
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    assert driver.interrupted == [1]
    assert len(driver.messages) == 2
    assert err.count("WARNING: codex m waits for the provider (capacity): ") == 1
    assert err.count("WARNING: codex m at capacity; retry 1 of 2 in 5s") == 1
    during = driver.seen[0]
    assert during["waiting"]["kind"] == "capacity"
    assert during["waiting"]["message"] == driver.message
    assert during["waiting"]["since"] > 0
    assert during["attempts"][-1]["provider_kind"] == "capacity"
    assert during["state"] is None
    saved = record.load_outcome(run, 1)
    assert "waiting" not in saved
    assert record.provider_wait(run) is None
    assert [a["result"] for a in saved["attempts"]] == ["failed", "done"]
    assert [a["provider_kind"] for a in saved["attempts"]] == ["capacity", None]
    turns, errors = record.turn_results(run)
    assert errors == []
    assert "waiting" not in turns[0]
    assert turns[0]["exit"] == 0


def test_a_capacity_wait_without_retries_ends_at_73(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver = _WaitingDriver(env, ["wait:capacity"])
    assert _waiting_start(tmp_path, env, repo, monkeypatch, driver, "0") == 73
    out, err = capsys.readouterr()
    saved = record.load_outcome(record.load(_run_id(out), env), 1)
    assert driver.interrupted == [1]
    assert len(driver.messages) == 1
    assert saved["provider_kind"] == "capacity"
    assert saved["reason"] == f"codex waited for the provider: {driver.message}"
    assert "waiting" not in saved
    assert "capacity" in err.splitlines()[-1]


def test_another_provider_wait_ends_the_turn_after_the_stall_time(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver = _WaitingDriver(env, ["wait:outage"])
    assert _waiting_start(tmp_path, env, repo, monkeypatch, driver) == 73
    out, err = capsys.readouterr()
    saved = record.load_outcome(record.load(_run_id(out), env), 1)
    assert driver.interrupted == [1]
    assert len(driver.messages) == 1
    assert saved["provider_kind"] == "outage"
    assert saved["seconds"] >= 6
    assert err.count("WARNING: codex m waits for the provider (outage): ") == 1
    assert "did not change" not in err


def test_a_provider_wait_that_clears_leaves_the_turn_running(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver = _WaitingDriver(env, ["wait:outage"], clears_after=5)
    assert _waiting_start(tmp_path, env, repo, monkeypatch, driver) == 0
    out, err = capsys.readouterr()
    saved = record.load_outcome(record.load(_run_id(out), env), 1)
    assert driver.interrupted == []
    assert len(driver.messages) == 1
    assert err.count("waits for the provider") == 1
    assert "waiting" not in saved
    assert saved["provider_kind"] is None
    assert [a["provider_kind"] for a in saved["attempts"]] == [None]


def test_a_turn_that_ignores_the_wait_interrupt_stops_with_124(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver = _WaitingDriver(env, ["wait:capacity"], obeys=False)
    assert _waiting_start(tmp_path, env, repo, monkeypatch, driver) == 124
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    assert driver.interrupted == [1]
    assert len(driver.messages) == 1
    assert "did not end when interrupted during a provider wait" in err
    wait = record.provider_wait(run)
    assert wait is not None and wait["kind"] == "capacity"
    assert wait["interrupted"] is True
    assert run.status == record.RUNNING
    attempts = record.load_outcome(run, 1)["attempts"]
    assert [a["provider_kind"] for a in attempts] == ["capacity"]


@pytest.mark.parametrize("waiting_ready", [True, False])
def test_a_provider_wait_timer_is_not_a_screen_change(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    waiting_ready: bool,
) -> None:
    core_ = _core(env, stall=1)
    assert _start(core_, repo, _brief(tmp_path, "Task\n@reply done\n")) == 0
    run_id = _run_id(capsys.readouterr().out)
    saved = record.update(record.load(run_id, env), {"last_screen_change_at": None})
    now = 100.0

    class TimerDriver(StubDriver):
        def ready(self, run: record.Run) -> bool:
            return False

        def wait(self, run: record.Run) -> engines.TurnOutcome:
            return engines.TurnOutcome(engines.RUNNING)

        def stable_screen(self, screen: str) -> str:
            return screen.partition(" (")[0]

    def capture(run_id: str, previous: str | None) -> str | None:
        return f"Reconnecting... 1/5 ({now:g}s)"

    def sleep(seconds: float) -> None:
        nonlocal now
        now += 10

    monkeypatch.setattr(core_, "_screen_text", capture)
    monkeypatch.setattr(core_, "_session_state", lambda run_id: core.LIVE)
    monkeypatch.setattr(core.time, "time", lambda: now)
    monkeypatch.setattr(core.time, "monotonic", lambda: now)
    monkeypatch.setattr(core.time, "sleep", sleep)
    driver = TimerDriver("claude", script_path(env))
    with pytest.raises(RunError) as raised:
        if waiting_ready:
            core_._wait_ready(saved, driver)
        else:
            core_._wait_turn(saved, driver)
    assert raised.value.code == (71 if waiting_ready else 124)
    assert now == 160.0
    assert record.load(run_id, env).last_screen_change_at == 100.0


def test_status_warns_of_an_open_turn_that_waits_for_the_provider(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_id = _started(tmp_path, env, repo, capsys)
    run = record.load(run_id, env)
    waiting = {"kind": "outage", "message": "Reconnecting... 2/5", "since": 7.0}
    saved = record.load_outcome(run, 1)
    opened = {**saved, "state": None, "exit": None, "waiting": waiting}
    record.outcome_path(run, 1).write_text(json.dumps(opened))
    settled = {"status": run.status, "turn_state": run.turn_state}
    record.update(run, {"status": record.RUNNING, "turn_state": record.SENT})
    core_ = _core(env)
    for target in (run_id, None):
        assert core_.execute(lambda: core_.status(target, as_json=True)) == 0  # noqa: B023
        out, err = capsys.readouterr()
        document = json.loads(out)
        turn = (document if target else document[0])["turns"][0]
        assert turn["waiting"] == waiting
        assert (
            f"WARNING: run {run_id} waits for the provider (outage): "
            "Reconnecting... 2/5"
        ) in err.splitlines()
    record.update(record.load(run_id, env), settled)
    assert core_.execute(lambda: core_.status(run_id, as_json=True)) == 0
    assert "waits for the provider" not in capsys.readouterr().err


class _LeftoverDriver(StubDriver):
    """Shows the screens and turn states that a test lists, one per poll."""

    def __init__(self, env: dict[str, str], states: list[str]) -> None:
        super().__init__("codex", script_path(env))
        self.states = states
        self.polls = 0
        self.interrupts = 0
        self.saved: list[dict[str, Any]] = []

    def wait(self, run: record.Run) -> engines.TurnOutcome:
        self.saved.append(record.load_outcome(run, run.turn))
        state = self.states[min(self.polls, len(self.states) - 1)]
        self.polls += 1
        if state == "aborted":
            return engines.TurnOutcome(engines.DONE)
        if state == "done":
            return engines.TurnOutcome(engines.DONE, reply="done")
        return engines.TurnOutcome(engines.RUNNING)

    def provider_wait(self, screen: str) -> engines.ProviderWait | None:
        state = self.states[min(self.polls - 1, len(self.states) - 1)]
        return engines.ProviderWait("capacity", "full") if state == "wait" else None

    def interrupt(self, run: record.Run) -> None:
        self.interrupts += 1


def _leftover(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    states: list[str],
    *,
    interrupted: bool,
) -> tuple[Core, record.Run, _LeftoverDriver]:
    """Return a run whose open turn holds a wait an earlier command saved."""
    run_id = _started(tmp_path, env, repo, capsys)
    run = record.load(run_id, env)
    waiting = {"kind": "capacity", "message": "full", "since": 5.0}
    saved = record.load_outcome(run, 1)
    record.outcome_path(run, 1).write_text(
        json.dumps(
            {
                **saved,
                "state": None,
                "exit": None,
                "waiting": {
                    **waiting,
                    **({"interrupted": True} if interrupted else {}),
                },
            }
        )
    )
    run = record.update(run, {"status": record.RUNNING, "turn_state": record.SENT})
    core_ = _core(env)
    monkeypatch.setattr(core_, "_screen_text", lambda run_id, previous: "screen")
    monkeypatch.setattr(core_, "_session_state", lambda run_id: core.LIVE)
    return core_, run, _LeftoverDriver(env, states)


def test_a_wait_left_by_an_earlier_command_is_cleared_when_the_screen_shows_none(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    core_, run, driver = _leftover(
        tmp_path, env, repo, capsys, monkeypatch, ["running", "done"], interrupted=False
    )
    assert record.provider_wait(run) is not None
    outcome = core_._wait_turn(run, driver)
    assert outcome == engines.TurnOutcome(engines.DONE, reply="done")
    assert "waiting" in driver.saved[0] and "waiting" not in driver.saved[1]
    assert driver.saved[1]["attempts"][-1]["provider_kind"] is None
    assert driver.interrupts == 0
    assert "waits for the provider" not in capsys.readouterr().err


def test_recovery_ends_a_turn_that_an_earlier_command_interrupted_for_a_wait(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    core_, run, driver = _leftover(
        tmp_path, env, repo, capsys, monkeypatch, ["aborted"], interrupted=True
    )
    assert core_._wait_turn(run, driver) == engines.TurnOutcome(
        engines.FAILED,
        reason=f"{run.engine} waited for the provider: full",
        provider_error=True,
        provider_kind="capacity",
    )
    assert driver.interrupts == 0


def test_an_earlier_interrupt_still_counts_when_the_turn_ends_a_moment_later(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    core_, run, driver = _leftover(
        tmp_path,
        env,
        repo,
        capsys,
        monkeypatch,
        ["running", "running", "aborted"],
        interrupted=True,
    )
    outcome = core_._wait_turn(run, driver)
    assert (outcome.state, outcome.provider_kind) == (engines.FAILED, "capacity")
    assert driver.saved[2]["waiting"]["interrupted"] is True
    assert driver.interrupts == 0


def test_an_earlier_interrupt_that_did_not_end_the_turn_is_forgotten(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    core_, run, driver = _leftover(
        tmp_path,
        env,
        repo,
        capsys,
        monkeypatch,
        ["running", "running", "running", "aborted"],
        interrupted=True,
    )
    core_.stall_seconds = 3600
    now = 1000.0

    def sleep(seconds: float) -> None:
        nonlocal now
        now += core.WAIT_END_SECONDS

    monkeypatch.setattr(core.time, "monotonic", lambda: now)
    monkeypatch.setattr(core.time, "sleep", sleep)
    assert core_._wait_turn(run, driver) == engines.TurnOutcome(engines.DONE)
    assert "waiting" in driver.saved[1] and "waiting" not in driver.saved[3]
    assert driver.interrupts == 0


def test_recovery_after_the_failure_was_saved_ends_the_turn_the_same_way(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    core_, run, driver = _leftover(
        tmp_path, env, repo, capsys, monkeypatch, ["aborted"], interrupted=True
    )
    failed = engines.TurnOutcome(
        engines.FAILED,
        reason=f"{run.engine} waited for the provider: full",
        provider_error=True,
        provider_kind="capacity",
    )
    # The command stopped after it saved the failure and before the retry.
    core_._save_outcome(run, failed, 1.0)
    saved = record.load_outcome(run, 1)
    assert saved["state"] == engines.FAILED
    assert saved["waiting"]["interrupted"] is True
    assert core_._wait_turn(run, driver) == failed


def test_the_lead_interrupt_during_a_capacity_wait_cancels_the_resend(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    core_, run, _ = _leftover(
        tmp_path, env, repo, capsys, monkeypatch, ["wait"], interrupted=True
    )
    marker = run.folder / "turn-1.retry-cancelled"
    assert not marker.exists()
    assert core_.interrupt(run.id) == 0
    assert marker.exists()


def test_a_session_that_ends_at_the_wait_interrupt_is_handled_as_a_dead_engine(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    core_, run, driver = _leftover(
        tmp_path, env, repo, capsys, monkeypatch, ["wait"], interrupted=False
    )
    state = core.LIVE

    def interrupt(run: record.Run) -> None:
        nonlocal state
        state = core.DEAD
        raise tmux.TmuxError("no session")

    monkeypatch.setattr(driver, "interrupt", interrupt)
    monkeypatch.setattr(core_, "_session_state", lambda run_id: state)
    outcome = core_._wait_turn(run, driver)
    assert outcome.state == engines.FAILED
    assert outcome.reason is not None
    assert outcome.reason.startswith(f"the engine of {run.id} exited")
    assert record.load(run.id, env).status == record.FAILED


class _ExitDriver(StubDriver):
    """Classifies an engine's last words that say a request timed out."""

    def exit_outcome(self, words: str) -> engines.TurnOutcome | None:
        if "timed out" not in words:
            return None
        return engines.TurnOutcome(
            engines.FAILED, reason=words, provider_error=True, provider_kind="outage"
        )


def test_a_dead_engine_leaves_its_last_words_in_the_reason(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    brief = _brief(tmp_path, "Task\n@write e.txt e\n@exit Error: bad config\n")
    driver = _ExitDriver("claude", script_path(env))
    assert _start(_core(env, driver), repo, brief) == 71
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    reason = f"the engine of {run.id} exited before the turn ended: Error: bad config"
    assert f"emb run: {reason}" in err.splitlines()
    assert err.splitlines()[-1] == f"next: emb run --status {run.id}"
    saved = record.load_outcome(run, 1)
    assert (saved["exit"], saved["reason"]) == (71, reason)
    assert (saved["provider_error"], saved["provider_kind"]) == (False, None)
    assert saved["incomplete"] == "engine failure"


def test_a_dead_engine_that_could_not_reach_the_provider_is_73(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    words = "Error: account/read failed: discovery timed out (code -32603)"
    brief = _brief(tmp_path, f"Task\n@write e.txt e\n@exit {words}\n")
    driver = _ExitDriver("claude", script_path(env))
    assert _start(_core(env, driver), repo, brief) == 73
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    reason = f"the engine of {run.id} exited before the turn ended: {words}"
    lines = err.splitlines()
    assert f"emb run: {reason}" in lines
    assert lines[-1] == (
        f"next: emb run --close {run.id}, then emb run --engine <engine> "
        "--dir <git checkout> --task-file <file> (a new run after the provider's "
        "outage clears; the engine of this run ended)"
    )
    assert run.last_variant == "ended"
    saved = record.load_outcome(run, 1)
    assert (saved["exit"], saved["reason"]) == (73, reason)
    assert (saved["provider_error"], saved["provider_kind"]) == (True, "outage")
    assert saved["incomplete"] == "provider error"
    assert [a["provider_kind"] for a in saved["attempts"]] == ["outage"]
    assert (run.status, run.last_exit) == (record.FAILED, 73)
    assert len(run.commits) == 1


@pytest.mark.parametrize(
    ("words", "code"),
    [("Error: request timed out", 73), ("Error: bad config", 71), ("", 71)],
)
def test_an_engine_that_dies_before_its_brief_reports_its_last_words(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    words: str,
    code: int,
) -> None:
    program = (
        "import os, pathlib; "
        f"{words!r} and pathlib.Path(os.environ['STUB_PANE'], 'screen')"
        f".write_text({words!r} + '\\nPane is dead (status 1)\\n')"
    )

    class Broken(_ExitDriver):
        def command(self, run: record.Run, first_message: str) -> LaunchSpec:
            return LaunchSpec(
                argv=(sys.executable, "-I", "-c", program),
                cwd=Path(run.worktree),
                first_message="x",
            )

    driver = Broken("claude", script_path(env))
    assert _start(_core(env, driver), repo, _brief(tmp_path, "T\n")) == code
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    message = f"the engine of {run.id} exited before it took its brief"
    assert f"emb run: {message}{': ' + words if words else ''}" in err.splitlines()
    assert (run.status, run.turn, run.last_exit) == (record.FAILED, 0, code)
    close = f"next: emb run --close {run.id}, then emb run --engine <engine> "
    assert err.splitlines()[-1].startswith(close)
    assert ("outage clears" in err.splitlines()[-1]) == (code == 73)
    assert run.last_variant == "starting"


def test_a_run_continues_the_branch_of_an_earlier_run(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first_id = _started(tmp_path, env, repo, capsys, "Task\n@write a.txt one\n")
    first = record.load(first_id, env)
    brief = _brief(tmp_path, "Task\n@write b.txt two\n", "again.md")
    assert _start(_core(env), repo, brief, continue_run=first_id) == 0
    second = record.load(_run_id(capsys.readouterr().out), env)
    assert second.continues == first_id
    assert second.base == first.commits[-1]
    assert second.base_branch == first.base_branch
    assert second.branch != first.branch
    worktree = Path(second.worktree)
    assert (worktree / "a.txt").read_text() == "one\n"
    assert (worktree / "b.txt").read_text() == "two\n"
    saved = (second.folder / record.BRIEF_NAME).read_text()
    assert "## Work already done" in saved
    assert f"run {first_id} ({first.engine} {first.model})" in saved
    assert f"`git diff {first.base}..HEAD`" in saved
    argv = _core(env)._start_argv(
        second,
        StartOptions(
            engine="claude", dir=str(repo), task_file=brief, continue_run=first_id
        ),
    )
    assert argv[argv.index("--continue-run") + 1] == first_id
    third_brief = _brief(tmp_path, "Task\n@write c.txt three\n", "third.md")
    assert _start(_core(env), repo, third_brief, continue_run=second.id) == 0
    third = record.load(_run_id(capsys.readouterr().out), env)
    assert (
        f"`git diff {first.base}..HEAD`"
        in (third.folder / record.BRIEF_NAME).read_text()
    )
    assert record.load(first_id, env).continues is None
    assert "continues" not in first.to_json()


@pytest.mark.parametrize(
    ("case", "message"),
    [
        ("unknown", "--continue-run: "),
        ("read_only_new", "--continue-run needs an editing run"),
        ("read_only_old", "is read-only and has no branch"),
    ],
)
def test_continue_run_refusals(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    case: str,
    message: str,
) -> None:
    options: dict[str, Any] = {"continue_run": "codex-20260101-000000-abcdef"}
    if case != "unknown":
        earlier = _brief(tmp_path, "Earlier\n@reply done\n", "earlier.md")
        assert _start(_core(env), repo, earlier, read_only=case == "read_only_old") == 0
        options["continue_run"] = _run_id(capsys.readouterr().out)
        options["read_only"] = case == "read_only_new"
    assert _start(_core(env), repo, _brief(tmp_path, "Task\n"), **options) == 64
    assert message in capsys.readouterr().err


def _provider_failure(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> tuple[record.Run, list[str]]:
    """Start a claude run that edits a file and then fails with an outage."""
    brief = _brief(tmp_path, "Task\n@write work.txt w\n@provider rate limited\n")
    assert _start(_core(env), repo, brief) == 73
    out, err = capsys.readouterr()
    return record.load(_run_id(out), env), err.splitlines()


def test_the_fallback_report_waits_for_a_pending_owner_action(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = Path(env["HOME"]) / ".toolchain"
    folder.mkdir()
    monkeypatch.setattr(sandbox, "require", lambda *args, **kwargs: None)
    driver = _driver(env)
    monkeypatch.setattr(engines, "load_driver", lambda name, env=None: driver)
    choices.set_settings(
        {"sandbox.claude": "on", "provider.fallback": ["codex:gpt-5"]}, env=env
    )
    denial = f"Permission denied: '{folder}/python'"
    brief = _brief(tmp_path, f"Task\n@write work.txt w\n@provider limited; {denial}\n")
    start = ["run", "--engine", "claude", "--dir", str(repo), "--task-file", brief]
    assert main(start, env=env) == 73
    out, err = capsys.readouterr()
    run_id = _run_id(out)
    (owner,) = record.load(run_id, env).owner_wait
    lines = err.splitlines()
    assert owner in lines
    assert not any(line.startswith("next:") for line in lines)
    waiting = lines[-1]
    assert waiting.startswith("report: fallback; wait for the answer to the owner: ")
    assert waiting.endswith(f"check emb run --status {run_id} for the next step")

    def status() -> list[str]:
        """Return the standard error lines of `emb run --status`."""
        assert main(["run", "--status", run_id], env=env) == 0
        return capsys.readouterr().err.splitlines()

    assert status() == [owner, waiting]
    assert main(["run", "--answered", run_id], env=env) == 0
    capsys.readouterr()
    fallback, report = status()
    assert fallback.startswith(f"next: emb run --close {run_id}, then emb run ")
    assert f"--fallback-from {run_id}" in fallback
    assert report == exits.report(73, "fallback")


def test_a_provider_failure_holds_the_engine_and_names_the_fallback_start(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    choices.set_settings({"provider.fallback": ["codex:gpt-5"]}, env=env)
    run, lines = _provider_failure(tmp_path, env, repo, capsys)
    (hold,) = holds.active(env)
    assert (hold.engine, hold.model, hold.kind, hold.run) == (
        "claude",
        None,
        "outage",
        run.id,
    )
    assert 14 * 60 < hold.until - hold.since <= 15 * 60
    assert any(
        line.startswith("WARNING: claude is held after outage until ") for line in lines
    )
    start = (
        f"emb run --engine codex --model gpt-5 --effort high --dir {repo} "
        f"--task-file {run.folder / record.BRIEF_NAME} --fallback-from {run.id} "
        f"--continue-run {run.id}"
    )
    assert lines[-1] == f"next: emb run --close {run.id}, then {start}"
    # The record keeps the failure's own variant; the lines follow the list.
    assert run.last_variant == "outage"
    assert steps.shown_variant(run) == ("fallback", start)
    assert _core(env).step(run, "live")[1] == lines[-1]
    assert exits.report(73, "fallback", run=run.id) == (
        "report: fallback; the owner's fallback list names the worker of the "
        "next: line; run that line without a question; tell the owner which "
        "model failed, with which error, which model runs now and, when a "
        "WARNING: line says it, until when the failed model is held"
    )
    choices.set_settings({"provider.fallback": []}, env=env)
    assert _core(env).step(run, "live")[1] == (
        f"next: emb run --send {run.id} --message-file <file> "
        "(after the provider's outage clears)"
    )
    assert steps.shown_variant(run) == ("outage", None)
    # A list set after the failure names the fallback start as well.
    choices.set_settings({"provider.fallback": ["codex:gpt-5"]}, env=env)
    assert _core(env).step(run, "live")[1] == lines[-1]


@pytest.mark.parametrize("change", ["revoked", "reordered", "effort", "held"])
def test_fallback_admission_revalidates_the_current_owner_row(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    change: str,
) -> None:
    claim = "fall-claim"
    fallback_list = ["codex:gpt-5", "codex:gpt-mini"]
    settings: dict[str, object] = {
        "single.reviewer": "auto",
        "shortlist.codex": ["gpt-5@high", "gpt-mini@medium"],
        "provider.fallback": fallback_list,
    }
    choices.set_settings(settings, env=env)
    choices.claim(claim, env=env)
    claude, codex = _driver(env), _driver(env, "codex")
    _use_cli_drivers(monkeypatch, claude, codex)
    marker = tmp_path / "provider-failed"
    brief = _brief(tmp_path, f"Review\n@provider-once {marker} outage\n")
    assert main([
        "run", "--engine", "claude", "--model", "opus", "--owner-choice",
        "--read-only", "--claim", claim, "--dir", str(repo), "--task-file", brief,
    ], env=env) == exits.PROVIDER_ERROR  # fmt: skip
    out, err = capsys.readouterr()
    failed = record.load(_run_id(out), env)
    fallback = _next_start(err)
    assert "--continue-run" not in fallback
    assert main(["run", "--close", failed.id], env=env) == exits.OK
    capsys.readouterr()
    if change == "held":
        holds.start("codex", "gpt-5", "capacity", 15, env=env)
    else:
        changes: dict[str, dict[str, object]] = {
            "revoked": {"provider.fallback": []},
            "reordered": {"provider.fallback": fallback_list[::-1]},
            "effort": {"shortlist.codex": ["gpt-5@low", "gpt-mini@medium"]},
        }
        choices.set_settings(changes[change], env=env)
    for args in (fallback, [*fallback, "--dry-run"]):
        assert main(args, env=env) == exits.REFUSED
        out, err = capsys.readouterr()
        assert not out
        assert f"next: emb run --status {failed.id}" in err
    assert not codex.commands
    assert [run.id for run in record.list_runs(env)[0]] == [failed.id]

    # The restored owner row accepts the closed run and an equivalent brief path.
    choices.set_settings(settings, env=env)
    if change == "held":
        assert holds.release("codex", "gpt-5", env=env)
    alias = tmp_path / "alias with spaces.md"
    alias.symlink_to(failed.folder / record.BRIEF_NAME)
    monkeypatch.chdir(tmp_path)
    fallback = _with_arg(fallback, "--task-file", f"./{alias.name}")
    where = fallback.index("--fallback-from")
    reordered = [fallback[0], *fallback[where : where + 2], *fallback[1:where],
                 *fallback[where + 2 :]]  # fmt: skip
    assert main(reordered, env=env) == exits.OK
    ((run, _),) = codex.commands
    assert run.read_only and run.claim == claim and run.fallback_from == failed.id
    assert run.selection_origin == record.SELECTION_FALLBACK


def test_fallback_admission_binds_source_brief_checkout_and_continuation(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    choices.set_settings({"provider.fallback": ["codex:gpt-5"]}, env=env)
    failed, lines = _provider_failure(tmp_path, env, repo, capsys)
    fallback = _next_start("\n".join(lines))
    codex = _driver(env, "codex")
    _use_cli_drivers(monkeypatch, codex)
    choices.claim("other-claim", env=env)
    source = failed.folder / record.BRIEF_NAME
    copy = _brief(tmp_path, source.read_text(), "copy.md")
    missing = str(tmp_path / "missing.md")
    assert main(_with_arg(fallback, "--task-file", missing), env=env) == exits.REFUSED
    err = capsys.readouterr().err
    assert f"cannot read {missing}" in err
    assert f"next: emb run --status {failed.id}" in err
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", "--detach", str(linked), env=env)
    for invalid in (
        _with_arg(fallback, "--fallback-from", "missing-run"),
        _with_arg(fallback, "--model", "gpt-mini"),
        _with_arg(fallback, "--task-file", copy),
        _with_arg(fallback, "--dir", str(linked)),
        [*fallback, "--claim", "other-claim"],
        [*fallback, "--read-only"],
        fallback[: fallback.index("--continue-run")],
    ):
        assert main(invalid, env=env) == exits.REFUSED
        assert "next: emb run --status" in capsys.readouterr().err
    for ineligible in (
        replace(failed, last_exit=0),
        replace(failed, turn=2),
        replace(failed, last_variant="uncertain"),
        replace(
            failed, last_reason="capacity retry delivery is uncertain; ask the lead"
        ),
        replace(failed, turn_state=record.SENT),
        replace(failed, parent=record.parent("panel")),
    ):
        record.save(ineligible)
        assert main(fallback, env=env) == exits.REFUSED
        assert f"next: emb run --status {failed.id}" in capsys.readouterr().err
    record.save(replace(failed, last_variant=None))
    outcome = record.load_outcome(failed, failed.turn)
    outcome["attempts"][-1].update(sending=True, sent=False)
    record.write_private(record.outcome_path(failed, failed.turn), json.dumps(outcome))
    assert main(fallback, env=env) == exits.REFUSED
    assert f"next: emb run --status {failed.id}" in capsys.readouterr().err
    assert not codex.commands
    assert [run.id for run in record.list_runs(env)[0]] == [failed.id]


@pytest.mark.parametrize("legacy", [False, True])
def test_fallback_preparation_retry_uses_the_saved_attempt_and_current_plan(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    legacy: bool,
) -> None:
    claude, codex = _driver(env), _driver(env, "codex")
    _use_cli_drivers(monkeypatch, claude, codex)
    choices.set_settings({"provider.fallback": ["codex:gpt-5"]}, env=env)
    marker = tmp_path / "provider-failed"
    brief = _brief(
        tmp_path, f"Task\n@write work.txt w\n@provider-once {marker} outage\n"
    )
    assert _start(_core(env, claude), repo, brief) == exits.PROVIDER_ERROR
    out, err = capsys.readouterr()
    failed = record.load(_run_id(out), env)
    fallback = _next_start(err)
    assert main(["run", "--close", failed.id], env=env) == exits.OK
    capsys.readouterr()
    choices.set_settings({"worktree.prepare": {str(repo): "exit 1"}}, env=env)
    assert main(fallback, env=env) == exits.PREPARATION_FAILED
    out, err = capsys.readouterr()
    prep_failed = record.load(_run_id(out), env)
    retry = _next_start(err)
    assert retry[retry.index("--task-file") + 1] == str(
        prep_failed.folder / record.BRIEF_NAME
    )
    assert prep_failed.fallback_from == prep_failed.continues == failed.id
    if legacy:
        index = retry.index("--retry-of")
        del retry[index : index + 2]
        record.save(
            replace(prep_failed, selection_origin=None, start_argv=("emb", *retry))
        )
    choices.set_settings({"worktree.prepare": {}, "provider.fallback": []}, env=env)
    assert main(retry, env=env) == exits.REFUSED
    assert f"next: emb run --status {failed.id}" in capsys.readouterr().err
    assert not codex.commands
    choices.set_settings({"provider.fallback": ["codex:gpt-5"]}, env=env)
    assert main(retry, env=env) == exits.OK
    ((run, _),) = codex.commands
    assert run.fallback_from == run.continues == failed.id
    assert run.base == failed.commits[-1]
    saved = (run.folder / record.BRIEF_NAME).read_text()
    assert saved.count(core.HANDOVER_HEADING) == 1


def test_fallback_revoked_during_preparation_reaches_no_driver(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    choices.set_settings({"provider.fallback": ["codex:gpt-5"]}, env=env)
    failed, lines = _provider_failure(tmp_path, env, repo, capsys)
    choices.set_settings({"worktree.prepare": {str(repo): "true"}}, env=env)
    codex = _driver(env, "codex")
    _use_cli_drivers(monkeypatch, codex)
    prepare = Core._prepare

    def revoke(
        self: Core, run: record.Run, command: str, stop: threading.Event | None
    ) -> record.Run:
        prepared = prepare(self, run, command, stop)
        choices.set_settings({"provider.fallback": []}, env=env)
        return prepared

    monkeypatch.setattr(Core, "_prepare", revoke)
    assert main(_next_start("\n".join(lines)), env=env) == exits.REFUSED
    out, err = capsys.readouterr()
    attempt = record.load(_run_id(out), env)
    assert attempt.last_exit == exits.REFUSED and attempt.turn == 0
    assert not codex.commands
    assert _core(env).step(attempt, core.MISSING)[1] == (
        f"next: emb run --status {failed.id}"
    )
    assert f"next: emb run --status {failed.id}" in err


def test_a_start_on_a_held_worker_goes_to_the_fallback_entry(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    choices.set_settings({"provider.fallback": ["codex:gpt-5"]}, env=env)
    _provider_failure(tmp_path, env, repo, capsys)
    brief = _brief(tmp_path, "Next\n@reply done\n", "next.md")
    assert _start(_core(env), repo, brief) == 0
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    assert (run.engine, run.model, run.effort) == ("codex", "gpt-5", "high")
    assert any(
        line.startswith("WARNING: claude is held after outage until ")
        and line.endswith("; starting codex gpt-5 from the fallback list")
        for line in err.splitlines()
    )
    # A panel member runs as named, even when its worker is held.
    base = git(repo, "rev-parse", "HEAD", env=env)
    parent = record.parent("panel", "panel-20261124-000000-123abc")
    assert parent is not None
    assert (
        _start(_core(env), repo, brief, read_only=True, base=base, parent=parent) == 0
    )
    member = record.load(_run_id(capsys.readouterr().out), env)
    assert member.engine == "claude"


@pytest.mark.parametrize(
    ("engine", "model", "speed"),
    [("claude", "opus", None), ("codex", "gpt-mini", "fast")],
)
def test_held_codex_model_uses_replacement_speed(
    tmp_path: Path,
    env: dict[str, str],
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    engine: str,
    model: str,
    speed: str | None,
) -> None:
    choices.set_settings(
        {
            "shortlist.codex": ["gpt-5@high", "gpt-mini@low"],
            "fast.codex": ["gpt-mini"],
            "provider.fallback": [f"{engine}:{model}"],
        },
        env=env,
    )
    holds.start("codex", "gpt-5", "capacity", 15, env=env)
    brief = _brief(tmp_path, "Task\n@reply done\n")
    assert _start(_core(env), repo, brief, engine="codex", model="gpt-5") == 0
    saved = record.load(_run_id(capsys.readouterr().out), env)
    assert (saved.engine, saved.model, saved.speed) == (engine, model, speed)


def test_a_successful_turn_ends_the_hold(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _provider_failure(tmp_path, env, repo, capsys)
    assert [hold.name() for hold in holds.active(env)] == ["claude"]
    # With no fallback entry the held worker is started as before.
    assert _start(_core(env), repo, _brief(tmp_path, "Next\n@reply ok\n", "n.md")) == 0
    out, err = capsys.readouterr()
    assert record.load(_run_id(out), env).engine == "claude"
    assert "from the fallback list" not in err
    assert holds.active(env) == []


def test_no_hold_is_recorded_when_the_owner_sets_every_job(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    choices.set_settings(
        {"provider.hold_minutes": "0", "provider.fallback": ["codex:gpt-5"]}, env=env
    )
    run, lines = _provider_failure(tmp_path, env, repo, capsys)
    assert holds.active(env) == []
    assert not any("is held after" in line for line in lines)
    assert lines[-1].startswith(f"next: emb run --close {run.id}, then emb run ")


def test_a_chain_of_fallback_starts_ends_when_the_list_is_used_up(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    choices.set_settings(
        {
            "provider.hold_minutes": "0",
            "provider.fallback": ["codex:gpt-5", "claude:opus"],
        },
        env=env,
    )
    first, lines = _provider_failure(tmp_path, env, repo, capsys)
    assert "--engine codex --model gpt-5" in lines[-1]
    brief = str(first.folder / record.BRIEF_NAME)
    options = {"engine": "codex", "model": "gpt-5", "effort": "high"}
    code = _start(
        _core(env),
        repo,
        brief,
        fallback_from=first.id,
        continue_run=first.id,
        **options,
    )
    assert code == 73
    out, err = capsys.readouterr()
    second = record.load(_run_id(out), env)
    assert (second.fallback_from, second.continues) == (first.id, first.id)
    assert "fallback_from" not in first.to_json()
    assert [run.id for run in record.linked(second, "fallback_from")] == [first.id]
    # Without holds, the first worker is still not named again.
    assert err.splitlines()[-1] == (
        f"next: emb run --send {second.id} --message-file <file> "
        "(after the provider's outage clears)"
    )
    assert steps.shown_variant(second) == ("outage", None)
    argv = _core(env)._start_argv(
        second,
        StartOptions(dir=str(repo), task_file=brief, fallback_from=first.id, **options),
    )
    assert argv[argv.index("--fallback-from") + 1] == first.id


def test_a_run_that_only_continues_hands_its_branch_to_the_fallback_start(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first_id = _started(tmp_path, env, repo, capsys, "Task\n@write a.txt one\n")
    first = record.load(first_id, env)
    choices.set_settings(
        {"provider.hold_minutes": "0", "provider.fallback": ["codex:gpt-5"]}, env=env
    )
    brief = _brief(tmp_path, "Task\n@provider rate limited\n", "again.md")
    assert _start(_core(env), repo, brief, continue_run=first_id) == 73
    out, err = capsys.readouterr()
    second = record.load(_run_id(out), env)
    assert second.commits == ()
    assert record.work_tip(second) == first.commits[-1]
    assert record.first_base(second) == first.base
    assert err.splitlines()[-1].endswith(
        f"--fallback-from {second.id} --continue-run {second.id}"
    )


def test_a_continued_run_without_a_commit_is_verified_from_the_first_base(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first_id = _started(
        tmp_path, env, repo, capsys, "Task\n@write a.txt one\n@write b.txt two\n"
    )
    first = record.load(first_id, env)
    assert record.work_tip(first) == first.commits[-1]
    assert record.first_base(first) == first.base
    brief = _brief(tmp_path, "Task\n@reply nothing left\n", "again.md")
    assert _start(_core(env), repo, brief, continue_run=first_id) == 0
    second = record.load(_run_id(capsys.readouterr().out), env)
    assert second.commits == ()
    step, line = _core(env).step(second, "live")
    assert step == "merge" and line is not None
    assert f"--branch {second.branch} " in line
    assert " --expect-files 2, then emb merge " in line
    third_brief = _brief(tmp_path, "Task\n@write c.txt three\n", "third.md")
    assert _start(_core(env), repo, third_brief, continue_run=second.id) == 0
    third = record.load(_run_id(capsys.readouterr().out), env)
    assert record.first_base(third) == first.base
    assert " --expect-files 3, then " in (_core(env).step(third, "live")[1] or "")


def test_a_saved_brief_with_a_handover_note_gets_one_note(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first_id = _started(tmp_path, env, repo, capsys, "Task\n@write a.txt one\n")
    brief = _brief(tmp_path, "Task\n@write b.txt two\n", "again.md")
    assert _start(_core(env), repo, brief, continue_run=first_id) == 0
    second = record.load(_run_id(capsys.readouterr().out), env)
    saved = str(second.folder / record.BRIEF_NAME)
    assert _start(_core(env), repo, saved, continue_run=second.id) == 0
    third = record.load(_run_id(capsys.readouterr().out), env)
    text = (third.folder / record.BRIEF_NAME).read_text()
    assert text.count("## Work already done") == 1
    assert f"run {second.id} " in text and f"run {first_id} " not in text
    assert text.startswith("Task\n@write b.txt two\n")


def test_a_provider_error_on_a_later_turn_names_no_fallback_start(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    choices.set_settings({"provider.fallback": ["codex:gpt-5"]}, env=env)
    run_id = _started(tmp_path, env, repo, capsys, "Task\n@write a.txt one\n")
    message = _brief(tmp_path, "@provider rate limited\n", "message.md")
    assert _core(env).execute(lambda: _core(env).send(run_id, message)) == 73
    err = capsys.readouterr().err
    run = record.load(run_id, env)
    assert steps.shown_variant(run) == ("outage", None)
    assert err.splitlines()[-1] == (
        f"next: emb run --send {run_id} --message-file <file> "
        "(after the provider's outage clears)"
    )
    # The failure still holds the engine for later starts.
    assert [hold.name() for hold in holds.active(env)] == ["claude"]


def test_a_start_that_cannot_reach_the_provider_is_held_and_names_the_fallback(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    choices.set_settings({"provider.fallback": ["codex:gpt-5"]}, env=env)
    words = "Error: request timed out"
    program = (
        "import os, pathlib; "
        "pathlib.Path(os.environ['STUB_PANE'], 'screen')"
        f".write_text({words!r} + '\\nPane is dead (status 1)\\n')"
    )

    class Broken(_ExitDriver):
        def command(self, run: record.Run, first_message: str) -> LaunchSpec:
            return LaunchSpec(
                argv=(sys.executable, "-I", "-c", program),
                cwd=Path(run.worktree),
                first_message="x",
            )

    driver = Broken("claude", script_path(env))
    assert _start(_core(env, driver), repo, _brief(tmp_path, "T\n")) == 73
    out, err = capsys.readouterr()
    run = record.load(_run_id(out), env)
    (hold,) = holds.active(env)
    assert (hold.engine, hold.model, hold.kind, hold.run) == (
        "claude",
        None,
        "outage",
        run.id,
    )
    assert (run.turn, run.last_variant) == (0, "starting")
    assert err.splitlines()[-1] == (
        f"next: emb run --close {run.id}, then emb run --engine codex --model gpt-5 "
        f"--effort high --dir {repo} --task-file {run.folder / record.BRIEF_NAME} "
        f"--fallback-from {run.id}"
    )
    assert (run.folder / record.BRIEF_NAME).read_text() == "T\n"


def test_a_held_fallback_start_does_not_return_to_a_worker_that_failed(
    tmp_path: Path, env: dict[str, str], repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    choices.set_settings({"provider.fallback": ["codex:gpt-5", "claude:opus"]}, env=env)
    first, _ = _provider_failure(tmp_path, env, repo, capsys)
    assert holds.release("claude", None, env=env)
    holds.start("codex", "gpt-5", "capacity", 15, env=env)
    brief = _brief(tmp_path, "Next\n@reply done\n", "next.md")
    options = {"engine": "codex", "model": "gpt-5", "effort": "high"}
    driver = _driver(env, "codex")
    assert _start(
        _core(env, driver), repo, str(first.folder / record.BRIEF_NAME),
        fallback_from=first.id, continue_run=first.id, **options,
    ) == exits.REFUSED  # fmt: skip
    out, err = capsys.readouterr()
    assert not out and not driver.commands
    assert f"next: emb run --status {first.id}" in err
    # A start of another job on the held model takes the released engine.
    assert _start(_core(env), repo, brief, **options) == 0
    out, err = capsys.readouterr()
    assert record.load(_run_id(out), env).engine == "claude"
    assert "; starting claude opus from the fallback list" in err
