"""Whether each engine is installed, signed in and connected on this machine.

An engine is connected when every requirement is met: its CLI is found and its
sign-in check passes. Each check is a local command with a timeout of
`TIMEOUT` seconds; none spends a model turn. A command that cannot run, exits
with an unexpected code, prints something unexpected or times out gives the
state `check failed` with a reason, never an exception.

Results are cached in `engines.json` in Ember's cache folder. OpenCode
Desktop CLI selection is validated for live status reads and preflight.
Snapshot readers use the saved connections without inspecting launchers.
Nothing refreshes the cache on a timer.

Every function takes an optional `env` mapping, which defaults to `os.environ`
and supplies `HOME`, the XDG variables and `PATH`.
"""

import contextlib
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from ember import paths

ENGINES = ("codex", "opencode", "claude")
"""The engines, in the order Ember lists them."""

TIMEOUT = 10
"""Seconds each check command may run."""

CACHE_NAME = "engines.json"
"""The status cache's file name in Ember's cache folder."""

CONNECTED = "connected"
NOT_INSTALLED = "not installed"
NOT_SIGNED_IN = "not signed in"
CHECK_FAILED = "check failed"
STATES = (CONNECTED, NOT_INSTALLED, NOT_SIGNED_IN, CHECK_FAILED)
"""Every engine state."""

INSTALL = {
    "codex": "npm install -g @openai/codex",
    "opencode": "curl -fsSL https://opencode.ai/install | bash",
    "claude": "curl -fsSL https://claude.ai/install.sh | bash",
}
"""The command that installs each engine's CLI."""

SIGN_IN_ARGS = {
    "codex": ("login",),
    "opencode": ("auth", "login"),
    "claude": ("auth", "login"),
}
"""The arguments to each engine's CLI that sign in."""

SIGN_IN_LABEL = {
    "codex": "a ChatGPT sign-in for Codex",
    "opencode": "at least one integration connected in OpenCode (use /connect)",
    "claude": "a Claude Code sign-in",
}
"""The sign-in requirement of each engine."""

CLAUDE_HIDDEN = ("CLAUDE_CODE_", "CLAUDECODE", "ANTHROPIC_")
"""Prefixes of variables removed before running `claude`.

A Claude worker never receives the calling session's own variables, so the
checks do not see them either.
"""

_LINE_LIMIT = 200

_OPENCODE_DESKTOP = "/usr/bin/opencode"
_OPENCODE_CLI = "/usr/share/opencode/opencode-cli"


@dataclass(frozen=True)
class Requirement:
    """One thing an engine needs before it is connected."""

    label: str
    """What is needed."""

    met: bool
    """Whether it is in place."""

    fix: str | None
    """The exact command that fixes it; `None` when met or not known."""

    def to_json(self) -> dict[str, Any]:
        """Return the requirement as a JSON-ready dict.

        Returns:
            `{"label", "met", "fix"}`.
        """
        return {"label": self.label, "met": self.met, "fix": self.fix}


@dataclass(frozen=True)
class EngineStatus:
    """One engine's state on this machine."""

    engine: str
    """`codex`, `opencode` or `claude`."""

    state: str
    """One of `STATES`."""

    reason: str | None
    """Why the engine is not connected; `None` when connected."""

    installed: bool
    """Whether the engine's CLI was found."""

    binary: str | None
    """The absolute path of the engine's CLI."""

    version: str | None
    """The first line the CLI printed for `--version`."""

    signed_in: bool | None
    """Whether the CLI reports the sign-in; `None` when it cannot be read."""

    connected: bool
    """Whether every requirement is met and every check ran."""

    requirements: tuple[Requirement, ...]
    """Each requirement and whether it is met."""

    checked_at: float
    """When the checks ran, in seconds since the epoch."""

    opencode_target: list[str | int] | None = field(
        default=None, compare=False, repr=False
    )
    """OpenCode file identity captured before probing and cached separately."""

    def to_json(self) -> dict[str, Any]:
        """Return the status as a JSON-ready dict.

        Returns:
            Public status fields, with `requirements` as a list of dicts.
        """
        return {
            "engine": self.engine,
            "state": self.state,
            "reason": self.reason,
            "installed": self.installed,
            "binary": self.binary,
            "version": self.version,
            "signed_in": self.signed_in,
            "connected": self.connected,
            "requirements": [item.to_json() for item in self.requirements],
            "checked_at": self.checked_at,
        }


def finite_number(value: object) -> float | None:
    """Return `value` as a float when it is a finite JSON number.

    Args:
        value: A decoded JSON value.

    Returns:
        The number, or `None` when `value` is not a finite int or float.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _optional_str(value: object) -> bool:
    return value is None or isinstance(value, str)


def _requirement_from_json(value: object) -> Requirement | None:
    if not isinstance(value, dict):
        return None
    label, met, fix = value.get("label"), value.get("met"), value.get("fix")
    if not isinstance(label, str) or not isinstance(met, bool):
        return None
    if not _optional_str(fix):
        return None
    return Requirement(label, met, fix)


def from_json(value: object) -> EngineStatus | None:
    """Rebuild a status from its `to_json()` form.

    Args:
        value: The decoded JSON value.

    Returns:
        The status, or `None` when `value` is not a valid status.
    """
    if not isinstance(value, dict):
        return None
    items = value.get("requirements")
    if not isinstance(items, list):
        return None
    requirements = [_requirement_from_json(item) for item in items]
    checked_at = finite_number(value.get("checked_at"))
    signed_in = value.get("signed_in")
    valid = (
        value.get("engine") in ENGINES
        and value.get("state") in STATES
        and _optional_str(value.get("reason"))
        and isinstance(value.get("installed"), bool)
        and _optional_str(value.get("binary"))
        and _optional_str(value.get("version"))
        and (signed_in is None or isinstance(signed_in, bool))
        and isinstance(value.get("connected"), bool)
        and checked_at is not None
        and all(item is not None for item in requirements)
    )
    if not valid or checked_at is None:
        return None
    return EngineStatus(
        engine=value["engine"],
        state=value["state"],
        reason=value["reason"],
        installed=value["installed"],
        binary=value["binary"],
        version=value["version"],
        signed_in=signed_in,
        connected=value["connected"],
        requirements=tuple(item for item in requirements if item is not None),
        checked_at=checked_at,
    )


def _env(env: Mapping[str, str] | None) -> Mapping[str, str]:
    return os.environ if env is None else env


def _check_engine(engine: str) -> None:
    if engine not in ENGINES:
        raise ValueError(f"unknown engine {engine!r}")


def opencode_paths() -> tuple[Path, Path]:
    """Return the Desktop launcher's and bundled CLI's package paths."""
    return Path(_OPENCODE_DESKTOP), Path(_OPENCODE_CLI)


def same_program(candidate: Path, program: Path) -> bool:
    """Match a program through symlinks and hard links, including dangling paths."""
    try:
        return candidate.samefile(program)
    except OSError:
        return os.path.realpath(candidate) == os.path.realpath(program)


def file_identity(path: Path) -> list[str | int]:
    """Recognize a replaced executable even when the launcher name is unchanged."""
    try:
        info = path.stat()
    except OSError:
        try:
            info = path.lstat()
        except OSError:
            return [str(path)]
    return [
        str(path),
        os.path.realpath(path),
        info.st_dev,
        info.st_ino,
        info.st_size,
        info.st_ctime_ns,
    ]


def cli_package(owner: str | None) -> bool:
    """Recognize explicit OpenCode CLI package names, optionally qualified."""
    return bool(re.fullmatch(r"opencode-(?:cli|ai)(?::[a-z0-9-]+)?", owner or ""))


def _system_cli(desktop: Path, env: Mapping[str, str]) -> bool:
    """Verify a CLI-only package at the otherwise reserved GUI path."""
    query = shutil.which("dpkg-query", path=env.get("PATH", os.defpath))
    if query is None:
        return False
    try:
        code, output = run_probe([query, "-S", str(desktop)], env)
    except ProbeError:
        return False
    owner, _, path = output.rstrip("\n").partition(": ")
    return code == 0 and path == str(desktop) and cli_package(owner)


def opencode_candidates(env: Mapping[str, str]) -> list[Path]:
    """List the PATH entries and vendor fallback in selection order."""
    search = env.get("PATH", os.defpath)
    folders = search.split(os.pathsep) if search else []
    candidates = [Path(folder) / "opencode" for folder in folders]
    candidates.append(paths.home_dir(env) / ".opencode/bin/opencode")
    return candidates


def opencode_launcher(
    env: Mapping[str, str],
    *,
    system_cli: Callable[[], bool] | None = None,
) -> tuple[str | None, bool]:
    """Select a CLI and flag Desktop encounters. Cached callers supply ownership."""
    desktop, cli = opencode_paths()
    encountered = False
    for candidate in opencode_candidates(env):
        if not os.path.lexists(candidate):
            continue
        if same_program(candidate, desktop):
            if (
                not os.path.lexists(cli)
                and not desktop.is_symlink()
                and desktop.is_file()
                and os.access(desktop, os.X_OK)
                and (system_cli() if system_cli else _system_cli(desktop, env))
            ):
                return str(candidate.absolute()), encountered
            encountered = True
            candidate = cli
            if same_program(cli, desktop):
                continue
        elif same_program(candidate, cli):
            encountered = True
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate.absolute()), encountered
    return None, encountered


def locate(engine: str, env: Mapping[str, str] | None = None) -> str | None:
    """Find an engine's CLI.

    Substitute the bundled CLI for OpenCode Desktop, skipping unusable
    launchers. Try `~/.opencode/bin/opencode` after the entries on `PATH`.

    Args:
        engine: `codex`, `opencode` or `claude`.
        env: The environment; `None` reads `os.environ`.

    Returns:
        The CLI's absolute path, or `None` when it is not found.

    Raises:
        ValueError: `engine` is not an engine.
    """
    _check_engine(engine)
    env = _env(env)
    if engine == "opencode":
        return opencode_launcher(env)[0]
    found = shutil.which(engine, path=env.get("PATH", os.defpath))
    return None if found is None else os.path.abspath(found)


def probe_env(engine: str, env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return the environment an engine's check commands run with.

    Args:
        engine: `codex`, `opencode` or `claude`.
        env: The environment; `None` reads `os.environ`.

    Returns:
        A copy of `env`; for `claude`, without the `CLAUDE_HIDDEN` variables.
    """
    env = _env(env)
    if engine == "claude":
        return {
            key: value
            for key, value in env.items()
            if not key.startswith(CLAUDE_HIDDEN)
        }
    return dict(env)


class ProbeError(Exception):
    """A check command could not run or did not finish."""


def first_line(text: str) -> str:
    """Return the first non-empty line of `text`, stripped and shortened.

    Args:
        text: Command output.

    Returns:
        The line, at most 200 characters, or `(no output)`.
    """
    for line in text.splitlines():
        if line.strip():
            return line.strip()[:_LINE_LIMIT]
    return "(no output)"


def run_probe(argv: list[str], env: Mapping[str, str]) -> tuple[int, str]:
    """Run a check command with standard error merged into its output.

    Args:
        argv: The command and its arguments.
        env: The command's whole environment.

    Returns:
        The exit code and the output.

    Raises:
        ProbeError: The command cannot run or exceeds `TIMEOUT` seconds.
    """
    shown = shlex.join([Path(argv[0]).name, *argv[1:]])
    try:
        done = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            env=dict(env),
            timeout=TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise ProbeError(f"{shown} did not finish within {TIMEOUT} seconds") from None
    except OSError as error:
        raise ProbeError(f"{shown} could not run: {error.strerror or error}") from None
    return done.returncode, done.stdout


def _version(binary: str, env: Mapping[str, str]) -> tuple[str | None, str | None]:
    """Return (version, failure reason) from `<binary> --version`."""
    try:
        code, output = run_probe([binary, "--version"], env)
    except ProbeError as error:
        return None, str(error)
    line = first_line(output)
    if code != 0:
        return None, f"{Path(binary).name} --version exited {code}: {line}"
    if not output.strip():
        return None, f"{Path(binary).name} --version printed nothing"
    return line, None


def _claude_signed_in(binary: str, env: Mapping[str, str]) -> bool:
    code, output = run_probe([binary, "auth", "status", "--json"], env)
    try:
        value = json.loads(output)
    except ValueError:
        value = None
    if isinstance(value, dict) and isinstance(value.get("loggedIn"), bool):
        return value["loggedIn"]
    if code != 0:
        raise ProbeError(f"claude auth status exited {code}: {first_line(output)}")
    raise ProbeError(f"claude auth status printed {first_line(output)!r}")


def _codex_signed_in(binary: str, env: Mapping[str, str]) -> bool:
    code, output = run_probe([binary, "login", "status"], env)
    lowered = output.lower()
    if "not logged in" in lowered:
        return False
    if code == 0 and "chatgpt" in lowered:
        return True
    if code == 0 and "logged in" in lowered:
        return False
    if code != 0:
        raise ProbeError(f"codex login status exited {code}: {first_line(output)}")
    raise ProbeError(f"codex login status printed {first_line(output)!r}")


_AUTH_LINE = re.compile(
    r"(?P<name>.+?)\s+\(?(?P<method>oauth|api(?:\s+key)?|well-?known|env)\)?"
    r"(?:\s+\S.*)?",
    re.IGNORECASE,
)
_AUTH_LOGIN = {"oauth": "oauth", "api": "api", "api key": "api"}
_AUTH_COLUMNS = re.compile(r"(?P<name>\S.*?)\s{2,}\S.*?\s{2,}stored", re.IGNORECASE)


def parse_opencode_auth(output: str) -> tuple[tuple[str, str | None], ...]:
    """Read integration display names and login methods from auth-list output.

    OpenCode 1 prints `●  <name> <method>` lines inside terminal borders;
    OpenCode 2 prints `<name>  <method>  <state>` columns, where the method is
    `OAuth` or `API key`. OpenCode 2.3 prints `<name>  <label>  stored`
    columns, where the middle column is a display label rather than a method;
    such a line is connected with an unknown login method. ANSI styling and
    borders are ignored. `oauth` and `api` are the login methods; another
    recognized method, such as `wellknown` or `env`, is connected with an
    unknown login method. An
    explicit empty list is valid; output with neither credentials nor an
    empty-list message fails.

    Raises:
        ProbeError: The output is not a recognizable auth list.
    """
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", output)
    entries: list[tuple[str, str | None]] = []
    for line in text.splitlines():
        line = line.strip().lstrip("│┃┌└┐┘─●○◇◆■□ ").strip()
        match = _AUTH_LINE.fullmatch(line)
        if match:
            method = " ".join(match["method"].lower().split())
            entries.append((match["name"].strip(), _AUTH_LOGIN.get(method)))
        elif match := _AUTH_COLUMNS.fullmatch(line):
            entries.append((match["name"].strip(), None))
    if entries:
        return tuple(entries)
    if re.search(
        r"\b0 credentials?\b|\bno (?:authenticated integrations|credentials)\b",
        text,
        re.IGNORECASE,
    ):
        return ()
    raise ProbeError(f"opencode auth list printed {first_line(text)!r}")


def opencode_auth(
    binary: str, env: Mapping[str, str], version: str | None
) -> tuple[tuple[str, str | None], ...]:
    """Read connected integrations, using standalone mode for OpenCode 2."""
    match = re.fullmatch(
        r"(?:opencode\s+)?v?([0-9]+)\.[0-9]+\.[0-9]+(?:[-+][0-9A-Za-z.-]+)?",
        version or "",
    )
    argv = [binary, "auth", "list"]
    if match is not None and int(match[1]) >= 2:
        argv.append("--standalone")
    code, output = run_probe(argv, env)
    if code != 0:
        raise ProbeError(f"opencode auth list exited {code}: {first_line(output)}")
    return parse_opencode_auth(output)


def _opencode_signed_in(
    binary: str, env: Mapping[str, str], version: str | None
) -> bool:
    """Return whether at least one OpenCode integration is connected."""
    return bool(opencode_auth(binary, env, version))


_SIGNED_IN = {
    "codex": _codex_signed_in,
    "claude": _claude_signed_in,
}


def _sign_in_fix(engine: str, binary: str, env: Mapping[str, str]) -> str:
    """Return the sign-in command, naming the CLI as `PATH` finds it."""
    on_path = shutil.which(engine, path=env.get("PATH", os.defpath))
    program = engine if on_path and os.path.abspath(on_path) == binary else binary
    return shlex.join([program, *SIGN_IN_ARGS[engine]])


def _local_launcher(
    env: Mapping[str, str],
    binary: str | None,
    target: object,
) -> tuple[str | None, bool]:
    """Repeat selection without probing packages or trusting a changed system CLI."""
    desktop, _ = opencode_paths()

    def verified_system_cli() -> bool:
        if not binary or target is None:
            return False
        saved = Path(binary)
        return same_program(saved, desktop) and target == file_identity(saved)

    return opencode_launcher(env, system_cli=verified_system_cli)


def _same_target(env: Mapping[str, str], binary: str, target: object) -> bool:
    return (
        _local_launcher(env, binary, target)[0] == binary
        and file_identity(Path(binary)) == target
    )


def setup_current(item: EngineStatus, command: str, env: Mapping[str, str]) -> bool:
    """Verify the displayed OpenCode setup command without running any probes."""
    if not any(not req.met and req.fix == command for req in item.requirements):
        return False
    if item.binary is None:
        return item.state == NOT_INSTALLED and _local_launcher(env, None, None) == (
            None,
            False,
        )
    return (
        _same_target(env, item.binary, item.opencode_target)
        and _sign_in_fix("opencode", item.binary, env) == command
    )


def _changed_cli(item: EngineStatus) -> EngineStatus:
    """Discard all probe results and commands when the selected CLI changed."""
    return replace(
        item,
        state=CHECK_FAILED,
        reason="OpenCode CLI changed during the check. Check again.",
        version=None,
        signed_in=None,
        connected=False,
        requirements=tuple(
            replace(req, met=False, fix=None) for req in item.requirements
        ),
    )


def _check(engine: str, env: Mapping[str, str], now: float | None) -> EngineStatus:
    checked_at = time.time() if now is None else now
    if engine == "opencode":
        binary, desktop = opencode_launcher(env)
    else:
        binary, desktop = locate(engine, env), False
    if binary is None:
        reason = (
            "OpenCode Desktop has no usable bundled CLI. "
            "Repair it by reinstalling the Desktop amd64 .deb from "
            "https://opencode.ai/download"
            if desktop
            else f"the {engine} CLI is not installed"
        )
        return EngineStatus(
            engine=engine,
            state=CHECK_FAILED if desktop else NOT_INSTALLED,
            reason=reason,
            installed=False,
            binary=None,
            version=None,
            signed_in=None,
            connected=False,
            requirements=(
                Requirement(
                    f"the {engine} CLI", False, None if desktop else INSTALL[engine]
                ),
                Requirement(SIGN_IN_LABEL[engine], False, None),
            ),
            checked_at=checked_at,
        )
    target = file_identity(Path(binary)) if engine == "opencode" else None
    run_env = probe_env(engine, env)
    failures: list[str] = []
    version, failure = _version(binary, run_env)
    if failure is not None:
        failures.append(failure)
    signed_in: bool | None
    try:
        if engine == "opencode":
            if not _same_target(env, binary, target):
                raise ProbeError("OpenCode CLI changed during the check")
            signed_in = _opencode_signed_in(binary, run_env, version)
        else:
            signed_in = _SIGNED_IN[engine](binary, run_env)
    except ProbeError as error:
        signed_in = None
        failures.append(str(error))
    if failures:
        state, reason = CHECK_FAILED, "; ".join(failures)
    elif not signed_in:
        state, reason = NOT_SIGNED_IN, f"{SIGN_IN_LABEL[engine]} is missing"
    else:
        state, reason = CONNECTED, None
    sign_in = Requirement(
        SIGN_IN_LABEL[engine],
        signed_in is True,
        _sign_in_fix(engine, binary, env) if signed_in is False else None,
    )
    item = EngineStatus(
        engine=engine,
        state=state,
        reason=reason,
        installed=True,
        binary=binary,
        version=version,
        signed_in=signed_in,
        connected=state == CONNECTED,
        requirements=(Requirement(f"the {engine} CLI", True, None), sign_in),
        checked_at=checked_at,
        opencode_target=target,
    )
    if target is not None and not _same_target(env, binary, target):
        return _changed_cli(item)
    return item


def check(engine: str, env: Mapping[str, str] | None = None) -> EngineStatus:
    """Check one engine on this machine.

    The sign-in check runs only when the engine's CLI is found.

    Args:
        engine: `codex`, `opencode` or `claude`.
        env: The environment; `None` reads `os.environ`.

    Returns:
        The engine's status.

    Raises:
        ValueError: `engine` is not an engine.
    """
    _check_engine(engine)
    return _check(engine, _env(env), None)


def _check_all(env: Mapping[str, str], now: float | None) -> dict[str, EngineStatus]:
    with ThreadPoolExecutor(max_workers=len(ENGINES)) as pool:
        results = pool.map(lambda engine: _check(engine, env, now), ENGINES)
        return dict(zip(ENGINES, results, strict=True))


def check_all(env: Mapping[str, str] | None = None) -> dict[str, EngineStatus]:
    """Check every engine on this machine at once.

    Args:
        env: The environment; `None` reads `os.environ`.

    Returns:
        Each engine's status, keyed by engine, in `ENGINES` order.
    """
    return _check_all(_env(env), None)


def cache_path(env: Mapping[str, str] | None = None) -> Path:
    """Return the path of the status cache.

    Args:
        env: The environment; `None` reads `os.environ`.

    Returns:
        `engines.json` in Ember's cache folder.
    """
    return paths.cache_dir(env) / CACHE_NAME


def load_cache_file(path: Path) -> object | None:
    """Read a JSON cache file.

    Args:
        path: The file.

    Returns:
        The decoded value, or `None` when the file is missing, unreadable or
        not JSON.
    """
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None


def save_cache_file(path: Path, value: object, env: Mapping[str, str] | None) -> None:
    """Write a JSON cache file at mode 600, replacing it atomically.

    The value is written to a new private file beside `path`, which then
    replaces `path`, so a reader sees the old file or the new one whole.

    Args:
        path: The file, in Ember's cache folder.
        value: A JSON-ready value.
        env: The environment; `None` reads `os.environ`.

    Raises:
        OSError: The folder or the file cannot be written.
    """
    paths.replace_private_file(
        path, json.dumps(value).encode("utf-8"), root=paths.cache_dir(env)
    )


def _snapshot(
    env: Mapping[str, str] | None,
) -> tuple[dict[str, EngineStatus] | None, object]:
    try:
        path = cache_path(env)
    except OSError, KeyError:
        return None, None
    value = load_cache_file(path)
    if not isinstance(value, dict) or not isinstance(value.get("engines"), dict):
        return None, None
    result: dict[str, EngineStatus] = {}
    for engine in ENGINES:
        item = from_json(value["engines"].get(engine))
        if item is None or item.engine != engine:
            return None, None
        result[engine] = item
    target = value.get("opencode_target")
    if isinstance(target, list):
        result["opencode"] = replace(result["opencode"], opencode_target=target)
    return result, target


def cached(env: Mapping[str, str] | None = None) -> dict[str, EngineStatus] | None:
    """Read the saved connections without inspecting the current launchers."""
    return _snapshot(env)[0]


def _selection_changed(
    env: Mapping[str, str],
    item: EngineStatus,
    target: object,
) -> bool:
    """Compare the saved OpenCode executable with today's selection locally."""
    desktop, cli = opencode_paths()
    binary, encountered = _local_launcher(env, item.binary, target)
    # Legacy connections have no recorded target. Keep the snapshot outside
    # Desktop unless an alias could have changed what its name selects.
    if target is None and item.connected and not encountered:
        return (
            item.binary == str(cli)
            or (binary is not None and Path(binary).is_symlink())
            or (
                item.binary is not None
                and item.binary != str(desktop)
                and Path(item.binary).is_symlink()
            )
        )
    if binary is None:
        if encountered:
            return item.installed or item.state != CHECK_FAILED
        return target is not None or item.state != NOT_INSTALLED
    return item.binary != binary or file_identity(Path(binary)) != target


def preflight_cache(
    engine: str,
    env: Mapping[str, str],
) -> dict[str, EngineStatus] | None:
    """Require a current OpenCode target only for an OpenCode preflight."""
    if engine != "opencode":
        return cached(env)
    held, target = _snapshot(env)
    if held and _selection_changed(env, held[engine], target):
        return None
    return held


def read(
    env: Mapping[str, str] | None = None,
    *,
    refresh: bool = False,
    now: float | None = None,
) -> dict[str, EngineStatus]:
    """Return every engine's status, from the cache unless asked to refresh.

    Without a valid cache, or with `refresh`, every engine is checked.
    A changed OpenCode selection refreshes only its own result. A cache
    that cannot be written is left as it was.

    Args:
        env: The environment; `None` reads `os.environ`.
        refresh: Check the engines even when the cache is valid.
        now: The time recorded as `checked_at`; `None` for the current time.

    Returns:
        Each engine's status, keyed by engine, in `ENGINES` order.
    """
    env = _env(env)
    held, target = (None, None) if refresh else _snapshot(env)
    if held is not None:
        if not _selection_changed(env, held["opencode"], target):
            return held
        result = {**held, "opencode": _check("opencode", env, now)}
    else:
        result = _check_all(env, now)
    opencode = result["opencode"]
    if opencode.binary and not _same_target(
        env, opencode.binary, opencode.opencode_target
    ):
        return {**result, "opencode": _changed_cli(opencode)}
    if held is not None:
        # A full refresh may have replaced other connections during the probe.
        latest, latest_target = _snapshot(env)
        if (latest, latest_target) != (held, target):
            return {**(latest or held), "opencode": opencode}
    payload = {
        "engines": {name: item.to_json() for name, item in result.items()},
        "opencode_target": opencode.opencode_target,
    }
    with contextlib.suppress(OSError):
        save_cache_file(cache_path(env), payload, env)
    return result
