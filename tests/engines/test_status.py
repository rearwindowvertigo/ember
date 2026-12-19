import json
import os
import stat
from collections.abc import Mapping
from pathlib import Path

import pytest

from ember import paths
from ember.engines import status

T0 = 1_800_000_000.0


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    monkeypatch.setattr(status, "_OPENCODE_DESKTOP", str(tmp_path / "desktop/opencode"))
    monkeypatch.setattr(status, "_OPENCODE_CLI", str(tmp_path / "desktop/opencode-cli"))
    home = tmp_path / "home"
    home.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    return {
        "HOME": str(home),
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
        "PATH": str(bin_dir),
    }


def _stub(folder: Path, name: str, body: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)
    return path


def _bin(env: dict[str, str]) -> Path:
    return Path(env["PATH"])


CODEX_OK = """case "$1" in
--version) echo "codex-cli 1.2.3";;
login) echo "Logged in using ChatGPT";;
esac
"""

OPENCODE_OK = """case "$1" in
--version) echo "0.9.0";;
auth) echo "Credentials"; echo "OpenRouter api";;
esac
"""

CLAUDE_OK = """case "$1" in
--version) echo "2.1.0 (Claude Code)";;
auth) echo '{"loggedIn": true, "authMethod": "claude.ai"}';;
esac
"""


def _connect_all(env: dict[str, str]) -> None:
    _stub(_bin(env), "codex", CODEX_OK)
    _stub(_bin(env), "opencode", OPENCODE_OK)
    _stub(_bin(env), "claude", CLAUDE_OK)


# check


@pytest.mark.parametrize("engine", status.ENGINES)
def test_missing_cli_is_not_installed(engine: str, env: dict[str, str]) -> None:
    result = status.check(engine, env)
    assert result.state == status.NOT_INSTALLED
    assert result.installed is False
    assert result.binary is None
    assert result.version is None
    assert result.signed_in is None
    assert result.connected is False
    assert result.reason
    install, sign_in = result.requirements
    assert install.met is False
    assert install.fix == status.INSTALL[engine]
    assert sign_in.met is False
    assert sign_in.fix is None


def test_codex_connected(env: dict[str, str]) -> None:
    binary = _stub(_bin(env), "codex", CODEX_OK)
    result = status.check("codex", env)
    assert result.state == status.CONNECTED
    assert result.connected is True
    assert result.installed is True
    assert result.binary == str(binary)
    assert result.version == "codex-cli 1.2.3"
    assert result.signed_in is True
    assert result.reason is None
    assert all(item.met and item.fix is None for item in result.requirements)


def test_codex_not_logged_in(env: dict[str, str]) -> None:
    _stub(
        _bin(env),
        "codex",
        'case "$1" in --version) echo "codex-cli 1";; '
        'login) echo "Not logged in"; exit 1;; esac\n',
    )
    result = status.check("codex", env)
    assert result.state == status.NOT_SIGNED_IN
    assert result.signed_in is False
    assert result.connected is False
    sign_in = result.requirements[1]
    assert sign_in.met is False
    assert sign_in.fix == "codex login"


def test_codex_api_key_sign_in_is_not_enough(env: dict[str, str]) -> None:
    _stub(
        _bin(env),
        "codex",
        'case "$1" in --version) echo "codex-cli 1";; '
        'login) echo "Logged in using an API key";; esac\n',
    )
    result = status.check("codex", env)
    assert result.state == status.NOT_SIGNED_IN
    assert result.signed_in is False


def test_unexpected_sign_in_output_is_check_failed(env: dict[str, str]) -> None:
    _stub(
        _bin(env),
        "codex",
        'case "$1" in --version) echo "codex-cli 1";; '
        'login) echo; echo "segfault in status"; exit 139;; esac\n',
    )
    result = status.check("codex", env)
    assert result.state == status.CHECK_FAILED
    assert result.signed_in is None
    assert result.connected is False
    assert result.reason is not None
    assert "segfault in status" in result.reason
    assert "139" in result.reason
    assert result.requirements[1].fix is None


def test_unexpected_format_with_exit_0_is_check_failed(env: dict[str, str]) -> None:
    _stub(
        _bin(env),
        "codex",
        'case "$1" in --version) echo "codex-cli 1";; login) echo "hello";; esac\n',
    )
    result = status.check("codex", env)
    assert result.state == status.CHECK_FAILED
    assert result.reason is not None
    assert "hello" in result.reason


def test_failed_version_is_check_failed_but_keeps_sign_in(env: dict[str, str]) -> None:
    _stub(
        _bin(env),
        "codex",
        'case "$1" in --version) echo "broken" >&2; exit 2;; '
        'login) echo "Logged in using ChatGPT";; esac\n',
    )
    result = status.check("codex", env)
    assert result.state == status.CHECK_FAILED
    assert result.version is None
    assert result.signed_in is True
    assert result.connected is False
    assert result.reason is not None
    assert "broken" in result.reason


def test_timeout_is_check_failed(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(status, "TIMEOUT", 0.5)
    _stub(_bin(env), "codex", "exec /bin/sleep 30\n")
    result = status.check("codex", env)
    assert result.state == status.CHECK_FAILED
    assert result.reason is not None
    assert "did not finish" in result.reason


def test_cli_that_cannot_run_is_check_failed(env: dict[str, str]) -> None:
    path = _bin(env) / "codex"
    path.write_text("#!/nonexistent/interpreter\n")
    path.chmod(0o755)
    result = status.check("codex", env)
    assert result.state == status.CHECK_FAILED
    assert result.reason is not None
    assert "could not run" in result.reason


def test_claude_connected_and_hidden_variables_removed(env: dict[str, str]) -> None:
    _stub(
        _bin(env),
        "claude",
        'if [ -n "$ANTHROPIC_API_KEY$CLAUDECODE$CLAUDE_CODE_ENTRYPOINT" ]; then\n'
        '  echo "leaked"; exit 3\n'
        "fi\n" + CLAUDE_OK,
    )
    run_env = {
        **env,
        "ANTHROPIC_API_KEY": "x",
        "CLAUDECODE": "1",
        "CLAUDE_CODE_ENTRYPOINT": "cli",
    }
    result = status.check("claude", run_env)
    assert result.state == status.CONNECTED
    assert result.version == "2.1.0 (Claude Code)"


def test_claude_logged_out(env: dict[str, str]) -> None:
    _stub(
        _bin(env),
        "claude",
        'case "$1" in --version) echo "2.1.0";; '
        "auth) echo '{\"loggedIn\": false}'; exit 1;; esac\n",
    )
    result = status.check("claude", env)
    assert result.state == status.NOT_SIGNED_IN
    assert result.requirements[1].fix == "claude auth login"


def test_claude_output_not_json_is_check_failed(env: dict[str, str]) -> None:
    _stub(
        _bin(env),
        "claude",
        'case "$1" in --version) echo "2.1.0";; auth) echo "Unknown command";; esac\n',
    )
    result = status.check("claude", env)
    assert result.state == status.CHECK_FAILED
    assert result.reason is not None
    assert "Unknown command" in result.reason


@pytest.mark.parametrize(
    ("version", "auth_args"),
    [
        ("0.9.0", "auth list"),
        ("1.19.5", "auth list"),
        ("opencode v2.2.5", "auth list --standalone"),
        ("2.2.5", "auth list --standalone"),
        ("opencode v2.invalid", "auth list"),
        ("unknown", "auth list"),
    ],
)
@pytest.mark.parametrize(
    ("output", "signed_in"),
    [
        ("Credentials\nOpenRouter api", True),
        ("Anthropic oauth", True),
        ("No authenticated integrations", False),
    ],
)
def test_opencode_sign_in_uses_version(
    env: dict[str, str],
    tmp_path: Path,
    version: str,
    auth_args: str,
    output: str,
    signed_in: bool,
) -> None:
    """Probe sign-in with the arguments selected by the single version read."""
    calls = tmp_path / "opencode-calls"
    _stub(
        _bin(env),
        "opencode",
        f'echo "$*" >> "{calls}"\n'
        f'case "$*" in\n--version) echo "{version}";;\n'
        f'{auth_args!r}) echo "{output}";;\n'
        '*) echo "unexpected arguments"; exit 9;;\nesac\n',
    )
    result = status.check("opencode", env)
    assert calls.read_text().splitlines() == ["--version", auth_args]
    assert result.version == version
    assert result.signed_in is signed_in
    assert result.connected is signed_in
    assert result.state == (status.CONNECTED if signed_in else status.NOT_SIGNED_IN)
    assert result.requirements[1].fix == (None if signed_in else "opencode auth login")


@pytest.mark.parametrize("version", ["1.19.5", "opencode v2.2.5"])
def test_opencode_failed_auth_is_check_failed(
    env: dict[str, str], version: str
) -> None:
    """Report an auth command failure for either OpenCode version."""
    _stub(
        _bin(env),
        "opencode",
        f'case "$1" in --version) echo "{version}";; '
        'auth) echo "store unavailable"; exit 3;; esac\n',
    )
    result = status.check("opencode", env)
    assert result.state == status.CHECK_FAILED
    assert result.signed_in is None
    assert result.reason == "opencode auth list exited 3: store unavailable"


def test_opencode_failed_version_uses_legacy_auth(env: dict[str, str]) -> None:
    """Use the OpenCode 1 probe when the version command fails."""
    _stub(
        _bin(env),
        "opencode",
        'case "$*" in --version) echo "broken"; exit 2;; '
        '"auth list") echo "OpenRouter api";; *) exit 9;; esac\n',
    )
    result = status.check("opencode", env)
    assert result.state == status.CHECK_FAILED
    assert result.version is None
    assert result.signed_in is True
    assert result.reason == "opencode --version exited 2: broken"


def test_opencode_desktop_cli_selection(
    env: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only substitute the bundled CLI for its own desktop launcher."""
    desktop = _stub(_bin(env), "opencode", "echo 'opencode-rune 2.6.3 (stable)'")
    cli = _stub(
        tmp_path / "share/opencode",
        "opencode-cli",
        'case "$*" in\n'
        "--version) echo 'opencode v2.6.3';;\n"
        "'auth list --standalone') echo 'No authenticated integrations';;\n"
        "*) exit 1;;\nesac\n",
    )
    monkeypatch.setattr(status, "_OPENCODE_DESKTOP", str(desktop))
    monkeypatch.setattr(status, "_OPENCODE_CLI", str(cli))
    result = status.check("opencode", env)
    assert result.state == status.NOT_SIGNED_IN
    assert result.binary == str(cli)
    assert result.requirements[1].fix == f"{cli} auth login"

    custom = _stub(tmp_path / "custom", "opencode", OPENCODE_OK)
    override = {**env, "PATH": f"{custom.parent}:{env['PATH']}"}
    assert status.locate("opencode", override) == str(custom)
    cli.chmod(0o644)
    assert status.locate("opencode", env) is None
    fallback = {**env, "PATH": f"{env['PATH']}:{custom.parent}"}
    result = status.check("opencode", fallback)
    assert result.binary == str(custom)
    assert result.state == status.CONNECTED


@pytest.mark.parametrize("fallback", [False, True])
@pytest.mark.parametrize("damage", ["missing", "loop", "gui", "non-executable"])
def test_opencode_never_probes_gui(
    env: dict[str, str],
    tmp_path: Path,
    fallback: bool,
    damage: str,
) -> None:
    """Skip Desktop aliases both on PATH and in the vendor install folder."""
    marker = tmp_path / "ran-gui"
    gui = _stub(tmp_path / "app", "rune", f'echo ran > "{marker}"')
    desktop, cli = status.opencode_paths()
    desktop.parent.mkdir()
    desktop.symlink_to(gui)
    folder = Path(env["HOME"]) / ".opencode/bin" if fallback else _bin(env)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "opencode").symlink_to(desktop)
    if damage == "loop":
        cli.symlink_to(cli)
    elif damage == "gui":
        cli.symlink_to(gui)
    elif damage == "non-executable":
        cli.touch()
    result = status.check("opencode", env)
    assert result.state == status.CHECK_FAILED
    assert not result.installed and not result.connected
    assert result.binary is result.version is result.signed_in is None
    assert result.reason and "Desktop amd64 .deb" in result.reason
    assert "https://opencode.ai/download" in result.reason
    assert all(req.fix is None for req in result.requirements)
    assert not marker.exists()


def test_opencode_dangling_cli_alias_and_absent_install(
    env: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Switch between fresh install and repair without running any tool."""

    def unexpected(*args: object, **kwargs: object) -> None:
        pytest.fail("engine discovery started a subprocess")

    monkeypatch.setattr(status.subprocess, "Popen", unexpected)
    missing = status.read(env, now=T0)["opencode"]
    assert missing.state == status.NOT_INSTALLED
    assert missing.requirements[0].fix == status.INSTALL["opencode"]
    _, cli = status.opencode_paths()
    alias = _bin(env) / "opencode"
    alias.symlink_to(cli)
    damaged = status.read(env, now=T0 + 1)["opencode"]
    assert damaged.state == status.CHECK_FAILED
    assert damaged.reason and "Repair" in damaged.reason
    assert all(req.fix is None for req in damaged.requirements)
    assert status.read(env, now=T0 + 2)["opencode"] == damaged
    alias.unlink()
    assert status.read(env, now=T0 + 3)["opencode"].requirements == missing.requirements


def test_opencode_cached_sign_in_replaced_by_repair(env: dict[str, str]) -> None:
    """Drop a sign-in command after the selected Desktop CLI disappears."""
    desktop, cli = status.opencode_paths()
    _stub(desktop.parent, desktop.name, "exit 1")
    _stub(cli.parent, cli.name, OPENCODE_OK.replace("OpenRouter api", "0 credentials"))
    (_bin(env) / "opencode").symlink_to(desktop)
    first = status.read(env, now=T0)["opencode"]
    assert first.requirements[1].fix == f"{cli} auth login"
    cli.unlink()
    broken = status.read(env, now=T0 + 1)["opencode"]
    assert broken.state == status.CHECK_FAILED
    assert all(req.fix is None for req in broken.requirements)
    _stub(cli.parent, cli.name, OPENCODE_OK)
    assert status.read(env, now=T0 + 2)["opencode"].connected


@pytest.mark.parametrize("alias", [False, True])
def test_opencode_selection_changes_refresh_only_opencode(
    env: dict[str, str],
    alias: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Switch between Desktop and independent CLIs without losing other snapshots."""
    desktop, cli = status.opencode_paths()
    _stub(desktop.parent, desktop.name, "exit 1")
    _stub(cli.parent, cli.name, OPENCODE_OK.replace("0.9.0", "opencode v2.6.3"))
    independent = _stub(Path(env["HOME"]) / ".opencode/bin", "opencode", OPENCODE_OK)
    link = _bin(env) / "opencode"
    if alias:
        link.symlink_to(independent)
    else:
        env["PATH"] += f":{desktop.parent}"
    first = status.read(env, now=T0)
    if alias:
        link.unlink()
        link.symlink_to(cli)
    else:
        env["PATH"] = f"{independent.parent}:{env['PATH']}"
    with monkeypatch.context() as patch:

        def forbidden(*args: object, **kwargs: object) -> None:
            pytest.fail("saved connection read inspected launchers")

        patch.setattr(status, "opencode_launcher", forbidden)
        assert status.cached(env) == first
        assert status.preflight_cache("codex", env) == first
    assert status.preflight_cache("opencode", env) is None
    second = status.read(env, now=T0 + 1)
    assert second["codex"] == first["codex"] and second["claude"] == first["claude"]
    assert second["opencode"].version == ("opencode v2.6.3" if alias else "0.9.0")
    if alias:
        link.unlink()
        link.symlink_to(independent)
    else:
        env["PATH"] = str(desktop.parent)
    assert status.read(env, now=T0 + 2)["opencode"].version == first["opencode"].version


def test_opencode_system_cli_alias_reuses_verified_owner(
    env: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A verified CLI-only owner works through an alias without cached probes."""
    desktop, _ = status.opencode_paths()
    _stub(desktop.parent, desktop.name, OPENCODE_OK)
    _stub(_bin(env), "dpkg-query", 'echo "opencode-cli:amd64: $2"')
    alias = _bin(env) / "opencode"
    alias.symlink_to(desktop)
    held = status.read(env, now=T0)
    assert held["opencode"].connected
    assert held["opencode"].binary == str(alias)

    def unexpected(*args: object, **kwargs: object) -> None:
        pytest.fail("unchanged CLI-only package started a command")

    monkeypatch.setattr(status.subprocess, "Popen", unexpected)
    assert status.read(env, now=T0 + 1) == held
    assert status.preflight_cache("opencode", env) == held


@pytest.mark.parametrize("switch", ["--version", "auth"])
def test_opencode_alias_changes_during_check(
    env: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    switch: str,
) -> None:
    """Do not probe the GUI or publish credentials from a replaced CLI."""
    desktop, cli = status.opencode_paths()
    _stub(desktop.parent, desktop.name, "exit 1")
    _stub(cli.parent, cli.name, OPENCODE_OK.replace("OpenRouter api", "0 credentials"))
    standalone = _stub(tmp_path / "standalone", "opencode", OPENCODE_OK)
    alias = _bin(env) / "opencode"
    alias.symlink_to(standalone)
    probe = status.run_probe
    calls = []

    def redirect(argv: list[str], environment: Mapping[str, str]) -> tuple[int, str]:
        calls.append(argv[1])
        result = probe(argv, environment)
        if argv[1] == switch:
            alias.unlink()
            alias.symlink_to(desktop if switch == "--version" else cli)
        return result

    with monkeypatch.context() as patch:
        patch.setattr(status, "run_probe", redirect)
        result = status.read(env, now=T0)["opencode"]
    assert calls == (["--version"] if switch == "--version" else ["--version", "auth"])
    assert result.state == status.CHECK_FAILED and not result.connected
    assert result.signed_in is result.version is None
    assert all(req.fix is None for req in result.requirements)
    assert status.preflight_cache("opencode", env) is None
    assert status.read(env, now=T0 + 1)["opencode"].state == status.NOT_SIGNED_IN


def test_opencode_setup_rejects_shadowed_sign_in(env: dict[str, str]) -> None:
    """A GUI can shadow a bare command even when Ember finds the same fallback."""
    binary = _stub(
        _bin(env), "opencode", OPENCODE_OK.replace("OpenRouter api", "0 credentials")
    )
    item = status.check("opencode", env)
    assert status.setup_current(item, "opencode auth login", env)
    desktop, _ = status.opencode_paths()
    _stub(desktop.parent, desktop.name, "exit 1")
    env["PATH"] = f"{desktop.parent}:{env['PATH']}"
    assert status.locate("opencode", env) == str(binary)
    assert not status.setup_current(item, "opencode auth login", env)


def test_opencode_partial_recheck_preserves_concurrent_refresh(
    env: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Complete another full refresh inside the OpenCode-only probe."""
    first = status.read(env, now=T0)
    assert first["codex"].state == first["claude"].state == status.NOT_INSTALLED
    _connect_all(env)
    probe = status.run_probe
    refreshed: dict[str, status.EngineStatus] = {}

    def refresh(argv: list[str], environment: Mapping[str, str]) -> tuple[int, str]:
        monkeypatch.setattr(status, "run_probe", probe)
        refreshed.update(status.read(env, now=T0 + 2, refresh=True))
        return probe(argv, environment)

    monkeypatch.setattr(status, "run_probe", refresh)
    partial = status.read(env, now=T0 + 1)
    assert partial["opencode"].connected
    assert partial["codex"].connected and partial["claude"].connected
    assert status.cached(env) == refreshed


def test_opencode_legacy_cache_rechecks_alias(env: dict[str, str]) -> None:
    """A launcher string alone cannot identify the executable behind an alias."""
    _, cli = status.opencode_paths()
    _stub(cli.parent, cli.name, OPENCODE_OK)
    (_bin(env) / "opencode").symlink_to(cli)
    status.read(env, now=T0)
    path = status.cache_path(env)
    data = json.loads(path.read_text())
    del data["opencode_target"]
    path.write_text(json.dumps(data))
    assert status.read(env, now=T0 + 1)["opencode"].checked_at == T0 + 1


def test_opencode_found_in_its_install_folder(env: dict[str, str]) -> None:
    folder = Path(env["HOME"]) / ".opencode" / "bin"
    binary = _stub(
        folder, "opencode", OPENCODE_OK.replace("OpenRouter api", "0 credentials")
    )
    result = status.check("opencode", env)
    assert result.installed is True
    assert result.binary == str(binary)
    assert result.requirements[1].fix == f"{binary} auth login"


def test_unknown_engine_raises(env: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="unknown engine"):
        status.check("gpt", env)


def test_check_all_checks_every_engine(env: dict[str, str]) -> None:
    _connect_all(env)
    result = status.check_all(env)
    assert list(result) == list(status.ENGINES)
    assert all(item.connected for item in result.values())


def test_json_round_trip(env: dict[str, str]) -> None:
    _stub(_bin(env), "codex", CODEX_OK)
    for item in status.check_all(env).values():
        data = json.loads(json.dumps(item.to_json()))
        assert status.from_json(data) == item


# read and the cache


def test_read_writes_private_cache(env: dict[str, str]) -> None:
    _connect_all(env)
    result = status.read(env, now=T0)
    assert all(item.checked_at == T0 for item in result.values())
    path = status.cache_path(env)
    assert path == paths.cache_dir(env) / "engines.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert [entry.name for entry in path.parent.iterdir()] == ["engines.json"]
    assert status.cached(env) == result


def test_read_uses_cache_until_refresh(env: dict[str, str]) -> None:
    _connect_all(env)
    first = status.read(env, now=T0)
    (_bin(env) / "codex").unlink()
    assert status.read(env, now=T0 + 10**6) == first
    refreshed = status.read(env, refresh=True, now=T0 + 5)
    assert refreshed["codex"].state == status.NOT_INSTALLED
    assert refreshed["codex"].checked_at == T0 + 5
    assert status.cached(env) == refreshed


@pytest.mark.parametrize(
    "content",
    [
        "",
        "{not json",
        "[]",
        '{"engines": {}}',
        '{"engines": {"codex": {"engine": "codex"}}}',
    ],
)
def test_invalid_cache_is_absent(env: dict[str, str], content: str) -> None:
    path = status.cache_path(env)
    path.parent.mkdir(parents=True)
    path.write_text(content)
    assert status.cached(env) is None
    result = status.read(env, now=T0)
    assert result["codex"].state == status.NOT_INSTALLED
    assert status.cached(env) == result


def test_cache_with_engine_under_wrong_key_is_absent(env: dict[str, str]) -> None:
    status.read(env, now=T0)
    path = status.cache_path(env)
    data = json.loads(path.read_text())
    data["engines"]["codex"] = data["engines"]["claude"]
    path.write_text(json.dumps(data))
    assert status.cached(env) is None


def test_cache_that_cannot_be_written_is_ignored(env: dict[str, str]) -> None:
    cache_root = Path(env["XDG_CACHE_HOME"])
    cache_root.mkdir()
    (cache_root / "ember").write_text("a file, not a folder")
    result = status.read(env, now=T0)
    assert result["codex"].state == status.NOT_INSTALLED
    assert status.cached(env) is None


def test_save_cache_file_replaces_whole(env: dict[str, str]) -> None:
    path = paths.cache_dir(env) / "x.json"
    status.save_cache_file(path, {"a": 1}, env)
    status.save_cache_file(path, {"b": 2}, env)
    assert json.loads(path.read_text()) == {"b": 2}
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert sorted(entry.name for entry in path.parent.iterdir()) == ["x.json"]


OPENCODE_2_AUTH_LIST = (
    "Anthropic   OAuth                       stored\n"
    "OpenAI      OAuth                       stored\n"
    "OpenRouter  API key                     stored\n"
)
"""`opencode auth list --standalone` output captured from OpenCode 2.2.5."""


def test_parse_opencode_auth_reads_opencode_2_columns() -> None:
    assert status.parse_opencode_auth(OPENCODE_2_AUTH_LIST) == (
        ("Anthropic", "oauth"),
        ("OpenAI", "oauth"),
        ("OpenRouter", "api"),
    )


OPENCODE_2_3_AUTH_LIST = (
    "Claude Agent  Claude Agent                stored\n"
    "OpenRouter    OpenRouter                  stored\n"
)
"""`opencode auth list --standalone` output captured from OpenCode 2.3.2."""


def test_parse_opencode_auth_reads_opencode_2_3_columns() -> None:
    assert status.parse_opencode_auth(OPENCODE_2_3_AUTH_LIST) == (
        ("Claude Agent", None),
        ("OpenRouter", None),
    )


def test_parse_opencode_auth_reads_opencode_2_3_columns_with_ansi() -> None:
    output = (
        "\x1b[1mClaude Agent\x1b[0m  Claude Agent                "
        "\x1b[32mstored\x1b[0m\n"
    )
    assert status.parse_opencode_auth(output) == (("Claude Agent", None),)


def test_parse_opencode_auth_rejects_unrecognizable_output() -> None:
    with pytest.raises(status.ProbeError, match="opencode auth list printed"):
        status.parse_opencode_auth("Error: something went wrong\n")


def test_parse_opencode_auth_reads_opencode_1_lines() -> None:
    output = (
        "┌  Credentials ~/.local/share/opencode/auth.json\n│\n"
        "●  Anthropic oauth\n│\n●  Amazon Bedrock api\n│\n└  2 credentials\n"
    )
    assert status.parse_opencode_auth(output) == (
        ("Anthropic", "oauth"),
        ("Amazon Bedrock", "api"),
    )


def test_parse_opencode_auth_keeps_other_methods_without_login() -> None:
    assert status.parse_opencode_auth("Custom Gateway  wellknown  stored\n") == (
        ("Custom Gateway", None),
    )
