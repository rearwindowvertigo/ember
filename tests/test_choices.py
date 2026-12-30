import json
import multiprocessing
import shlex
import sqlite3
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from ember import choices, db, paths, skill
from ember.engines import status

T0 = 1_800_000_000.0
DAY = 24 * 60 * 60


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    home = tmp_path / "home"
    home.mkdir()
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    return {
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "PATH": str(empty_bin),
    }


def _db_path(env: dict[str, str]) -> Path:
    return paths.settings_db_path(env)


def _generation(env: dict[str, str]) -> int:
    return choices.read(env=env)["generation"]


def _answer(reply: dict[str, Any], key: str) -> tuple[object, str]:
    answer = reply["answers"][key]
    return answer["value"], answer["layer"]


def _raw(env: dict[str, str], sql: str, *args: object) -> None:
    conn = sqlite3.connect(_db_path(env))
    conn.execute(sql, args)
    conn.commit()
    conn.close()


VALID = [
    ("flow.review_rounds", "1"),
    ("flow.review_rounds", "4"),
    ("worker.network", "on"),
    ("worker.network", "off"),
    ("engine.claude", "off"),
    ("engine.codex", "on"),
    ("engine.opencode", "off"),
    ("shortlist.claude", ["opus@high", "sonnet-4.5@low"]),
    ("shortlist.codex", ["gpt-5_x@medium"]),
    ("shortlist.codex", []),
    ("shortlist.opencode", ["openrouter/qwen:free@high", "anthropic/claude-3.5"]),
    ("shortlist.opencode", []),
    ("single.writer", "ask"),
    ("single.reviewer", "ask"),
    ("single.writer_as", "subagent"),
    ("single.reviewer_as", "cli"),
    ("sandbox.codex", "on"),
    ("sandbox.codex", "off"),
    ("sandbox.opencode", "on"),
    ("sandbox.claude", "off"),
    ("sandbox.read", ["/opt/data", "/srv"]),
    ("sandbox.read", []),
    ("terminal", "gnome-terminal -- 'a b'"),
    ("app.autostart", "off"),
    ("updates.check", "on"),
    ("updates.check", "off"),
    ("app.theme", "dark"),
    ("benchmarks.score_margin", "0"),
    ("benchmarks.score_margin", "100"),
    ("benchmarks.lead_apps", ["all"]),
    ("benchmarks.lead_apps", ["codex", "claude"]),
    ("benchmarks.lead_apps", []),
    ("benchmarks.one_per_model", "on"),
]

INVALID = [
    ("flow.review_rounds", "0"),
    ("flow.review_rounds", "5"),
    ("flow.review_rounds", 2),
    ("worker.network", "yes"),
    ("worker.network", True),
    ("engine.claude", "ON"),
    ("shortlist.claude", ["opus"]),
    ("shortlist.claude", ["opus@High"]),
    ("shortlist.claude", ["opus@high", "opus@low"]),
    ("shortlist.claude", "opus@high"),
    ("shortlist.codex", ["-gpt@high"]),
    ("shortlist.codex", ["gpt@high\n"]),
    ("shortlist.codex", [""]),
    ("fast.codex", ["gpt", "gpt"]),
    ("fast.codex", ["gpt@high"]),
    ("fast.codex", "gpt"),
    ("shortlist.opencode", ["qwen@high"]),
    ("shortlist.opencode", ["a/b@x", "a/b"]),
    ("shortlist.opencode", ["a/:b"]),
    ("shortlist.opencode", [1]),
    ("single.writer", "codex"),
    ("single.writer", "gpt:x"),
    ("single.writer", "codex:gpt@high"),
    ("single.writer", "opencode:qwen"),
    ("single.reviewer", ""),
    ("single.writer_as", "agent"),
    ("sandbox.codex", "landlock"),
    ("sandbox.codex", "bubblewrap"),
    ("sandbox.opencode", "none"),
    ("sandbox.claude", "codex-bundled"),
    ("sandbox.read", ["relative/path"]),
    ("sandbox.read", ["/a", "/a"]),
    ("sandbox.read", [""]),
    ("terminal", ""),
    ("terminal", "   "),
    ("terminal", "xterm -e 'open"),
    ("app.autostart", "maybe"),
    ("updates.check", True),
    ("app.theme", "blue"),
    ("benchmarks.score_margin", "-1"),
    ("benchmarks.score_margin", "101"),
    ("benchmarks.score_margin", "5.0"),
    ("benchmarks.score_margin", 5),
    ("benchmarks.lead_apps", "all"),
    ("benchmarks.lead_apps", ["codex", "all"]),
    ("benchmarks.lead_apps", ["codex", "codex"]),
    ("benchmarks.lead_apps", ["claude", "other"]),
    ("benchmarks.one_per_model", True),
]


@pytest.mark.parametrize(("key", "value"), VALID)
def test_valid_value_is_saved_and_read(
    env: dict[str, str], key: str, value: object
) -> None:
    reply = choices.set_settings({key: value}, env=env)
    assert reply["settings"][key] == value
    assert _answer(choices.read(env=env), key) == (value, "setting")


@pytest.mark.parametrize(("key", "value"), INVALID)
def test_invalid_value_is_refused(env: dict[str, str], key: str, value: object) -> None:
    with pytest.raises(choices.InvalidChoiceError):
        choices.set_settings({key: value}, env=env)
    assert not _db_path(env).exists()


def test_unknown_key_is_refused(env: dict[str, str]) -> None:
    with pytest.raises(choices.InvalidChoiceError):
        choices.set_settings({"worker.colour": "on"}, env=env)
    with pytest.raises(choices.InvalidChoiceError):
        choices.clear_settings(["worker.colour"], env=env)
    with pytest.raises(choices.InvalidChoiceError):
        choices.read(request={"nope": "x"}, env=env)


def test_defaults(env: dict[str, str]) -> None:
    answers = choices.read(env=env)["answers"]
    values = {key: answer["value"] for key, answer in answers.items()}
    assert {answer["layer"] for answer in answers.values()} == {"default"}
    assert values == {
        "worker.network": "off",
        "worktree.prepare": {},
        "engine.claude": "on",
        "engine.codex": "on",
        "engine.opencode": "on",
        "shortlist.claude": [],
        "shortlist.codex": [],
        "fast.codex": [],
        "shortlist.opencode": [],
        "routing.pool": {},
        "single.writer": "ask",
        "single.writer_as": "cli",
        "single.reviewer": "ask",
        "single.reviewer_as": "cli",
        "multi.runs_as": "ask",
        "flow.review_rounds": "3",
        "gapcheck.reviewer": "same",
        "flow.writer": "same",
        "flow.reviewer": "same",
        "gapcheck.when": "always",
        "gapcheck.ask": "high",
        "flow.parallel": "4",
        "flow.stall": "10",
        "flow.whole_review": "on",
        "workflow.agents": "8",
        "workflow.late": "ask",
        "panel.members": [],
        "provider.capacity_retries": "2",
        "provider.capacity_wait": "30",
        "provider.fallback": [],
        "provider.hold_minutes": "15",
        "sandbox.codex": "off",
        "sandbox.opencode": "off",
        "sandbox.claude": "off",
        "sandbox.read": [],
        "sandbox.hidden_notices": [],
        "terminal": "xdg-terminal-exec",
        "app.autostart": "on",
        "updates.check": "on",
        "app.theme": "system",
        "benchmarks.score_margin": "5",
        "benchmarks.lead_apps": ["all"],
        "benchmarks.one_per_model": "off",
    }


def test_sandbox_defaults_to_on_when_bwrap_is_on_path(
    env: dict[str, str], tmp_path: Path
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    bwrap = bin_dir / "bwrap"
    bwrap.write_text("#!/bin/sh\n")
    bwrap.chmod(0o755)
    with_bwrap = {**env, "PATH": f"{env['PATH']}:{bin_dir}"}
    answers = choices.read(env=with_bwrap)["answers"]
    for engine in ("codex", "opencode", "claude"):
        assert answers[f"sandbox.{engine}"]["value"] == "on"
    answers = choices.read(env=env)["answers"]
    for engine in ("codex", "opencode", "claude"):
        assert answers[f"sandbox.{engine}"]["value"] == "off"


def test_codex_sandbox_defaults_to_on_with_a_bundled_bwrap(
    env: dict[str, str], tmp_path: Path
) -> None:
    package = tmp_path / "codex-package"
    (package / "bin").mkdir(parents=True)
    (package / "codex-resources").mkdir()
    (package / "codex-resources" / "bwrap").write_text("#!/bin/sh\n")
    codex = package / "bin" / "codex"
    codex.write_text("#!/bin/sh\n")
    codex.chmod(0o755)
    with_codex = {**env, "PATH": f"{env['PATH']}:{package / 'bin'}"}
    answers = choices.read(env=with_codex)["answers"]
    assert answers["sandbox.codex"]["value"] == "on"
    assert answers["sandbox.opencode"]["value"] == "off"
    assert answers["sandbox.claude"]["value"] == "off"


def test_missing_database_reads_defaults_without_creating_it(
    env: dict[str, str],
) -> None:
    reply = choices.read(env=env)
    assert reply["generation"] == 0
    assert reply["source_error"] is False
    assert reply["errors"] == []
    assert reply["claim"] is None
    assert reply["menu"]["single.writer"]["state"] == "ask"
    choices.read("run-000001", env=env)
    choices.snapshot(env=env)
    assert not (Path(env["XDG_CONFIG_HOME"])).exists()


def test_unreadable_database_raises_74(env: dict[str, str]) -> None:
    path = _db_path(env)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"this is not a database file at all" * 100)
    with pytest.raises(db.DatabaseUnavailableError) as info:
        choices.read(env=env)
    assert info.value.exit_code == 74
    with pytest.raises(db.DatabaseUnavailableError):
        choices.set_settings({"app.theme": "dark"}, env=env)


def test_newer_schema_raises_78(env: dict[str, str]) -> None:
    choices.set_settings({"app.theme": "dark"}, env=env)
    _raw(env, "UPDATE meta SET value = '2' WHERE key = 'schema'")
    with pytest.raises(db.UnsupportedSchemaError) as info:
        choices.read(env=env)
    assert info.value.exit_code == 78
    with pytest.raises(db.UnsupportedSchemaError):
        choices.set_settings({"app.theme": "light"}, env=env)


def test_settings_are_canonical_json(env: dict[str, str]) -> None:
    choices.set_settings({"shortlist.codex": ["a@b", "c@d"]}, env=env)
    conn = sqlite3.connect(_db_path(env))
    stored = conn.execute("SELECT value FROM settings").fetchone()[0]
    conn.close()
    assert stored == '["a@b","c@d"]'


# Menu values and shortlists


def test_menu_value_must_be_shortlisted_at_save(env: dict[str, str]) -> None:
    with pytest.raises(choices.InvalidChoiceError):
        choices.set_settings({"single.writer": "codex:gpt-5"}, env=env)
    with pytest.raises(choices.InvalidChoiceError):
        choices.set_once({"single.writer": "codex:gpt-5"}, env=env)
    choices.set_settings(
        {"shortlist.codex": ["gpt-5@high"], "single.writer": "codex:gpt-5"}, env=env
    )
    choices.set_once({"single.reviewer": "codex:gpt-5"}, env=env)


def test_menu_row_set(env: dict[str, str]) -> None:
    choices.set_settings(
        {
            "shortlist.claude": ["opus@high"],
            "shortlist.opencode": ["openrouter/qwen:free"],
            "single.writer": "claude:opus",
            "single.writer_as": "subagent",
            "single.reviewer": "opencode:openrouter/qwen:free",
        },
        env=env,
    )
    menu = choices.read(env=env)["menu"]
    assert menu["single.writer"] == {
        "value": "claude:opus",
        "state": "set",
        "engine": "claude",
        "model": "opus",
        "effort": "high",
        "run_as": "subagent",
        "reason": None,
    }
    assert menu["single.reviewer"]["state"] == "set"
    assert menu["single.reviewer"]["model"] == "openrouter/qwen:free"
    assert menu["single.reviewer"]["effort"] is None
    assert menu["single.reviewer"]["run_as"] is None


def test_saved_model_that_left_the_shortlist_reads_not_shortlisted(
    env: dict[str, str],
) -> None:
    choices.set_settings(
        {"shortlist.codex": ["gpt-5@high"], "single.writer": "codex:gpt-5"}, env=env
    )
    choices.set_settings({"shortlist.codex": ["o3@low"]}, env=env)
    reply = choices.read(env=env)
    assert reply["source_error"] is False
    assert _answer(reply, "single.writer") == ("codex:gpt-5", "setting")
    row = reply["menu"]["single.writer"]
    assert row["state"] == "not shortlisted"
    assert row["reason"]


def test_menu_row_engine_off(env: dict[str, str]) -> None:
    choices.set_settings(
        {
            "shortlist.codex": ["gpt-5@high"],
            "single.writer": "codex:gpt-5",
            "engine.codex": "off",
        },
        env=env,
    )
    row = choices.read(env=env)["menu"]["single.writer"]
    assert row["state"] == "engine off"
    assert row["reason"]


def test_menu_row_invalid() -> None:
    answers = {
        "single.writer": {"value": "nonsense", "layer": "request"},
        "single.writer_as": {"value": "cli", "layer": "default"},
    }
    row = choices.menu_row(answers, "single.writer")
    assert row["state"] == "invalid"
    assert row["reason"]


def test_menu_row_ask_has_reason(env: dict[str, str]) -> None:
    row = choices.read(env=env)["menu"]["single.reviewer"]
    assert row["state"] == "ask"
    assert row["reason"]


# Layers


def test_request_beats_one_time_beats_setting_beats_default(
    env: dict[str, str],
) -> None:
    choices.set_settings(
        {
            "single.writer_as": "subagent",
            "single.reviewer_as": "subagent",
            "single.reviewer": "ask",
        },
        env=env,
    )
    choices.set_once({"single.writer_as": "cli", "single.reviewer_as": "cli"}, env=env)
    reply = choices.claim(
        "run-000001", request={"single.writer_as": "subagent"}, env=env
    )
    assert _answer(reply, "single.writer_as") == ("subagent", "request")
    assert _answer(reply, "single.reviewer_as") == ("cli", "one-time")
    assert _answer(reply, "single.reviewer") == ("ask", "setting")
    assert _answer(reply, "single.writer") == ("ask", "default")


def test_ask_in_an_upper_layer_wins(env: dict[str, str]) -> None:
    choices.set_settings(
        {
            "shortlist.codex": ["gpt-5@high"],
            "single.writer": "codex:gpt-5",
            "single.reviewer": "codex:gpt-5",
        },
        env=env,
    )
    choices.set_once({"single.writer": "ask"}, env=env)
    reply = choices.claim("run-000001", request={"single.reviewer": "ask"}, env=env)
    assert _answer(reply, "single.writer") == ("ask", "one-time")
    assert _answer(reply, "single.reviewer") == ("ask", "request")
    assert reply["menu"]["single.writer"]["state"] == "ask"


@pytest.mark.parametrize(
    "key",
    [
        "worker.network",
        "shortlist.codex",
        "terminal",
        "routing.pool",
        "benchmarks.score_margin",
        "benchmarks.lead_apps",
        "benchmarks.one_per_model",
    ],
)
def test_request_or_once_for_standing_only_key_is_refused(
    env: dict[str, str], key: str
) -> None:
    value = choices.read(env=env)["answers"][key]["value"]
    with pytest.raises(choices.InvalidChoiceError):
        choices.read(request={key: value}, env=env)
    with pytest.raises(choices.InvalidChoiceError):
        choices.claim("run-000001", request={key: value}, env=env)
    with pytest.raises(choices.InvalidChoiceError):
        choices.set_once({key: value}, env=env)
    assert not _db_path(env).exists()


def test_invalid_request_is_refused_before_anything_is_written(
    env: dict[str, str],
) -> None:
    with pytest.raises(choices.InvalidChoiceError):
        choices.claim("run-000001", request={"single.writer": "bad"}, env=env)
    assert not _db_path(env).exists()


def test_read_without_id_shows_pending_once_beside_the_answers(
    env: dict[str, str],
) -> None:
    choices.set_once({"single.writer_as": "subagent"}, env=env, now=T0)
    reply = choices.read(env=env, now=T0 + 1)
    assert _answer(reply, "single.writer_as") == ("cli", "default")
    assert reply["once"] == {
        "values": {"single.writer_as": "subagent"},
        "set_at": T0,
        "expires_at": T0 + DAY,
    }
    assert choices.read(env=env, now=T0 + DAY)["once"] is None
    assert "once" not in choices.read("run-000001", env=env, now=T0 + 1)


def test_the_read_once_values_keep_a_pending_choice_across_writes(
    env: dict[str, str],
) -> None:
    choices.set_once({"flow.parallel": "2"}, env=env)
    pending = choices.read(env=env)["once"]["values"]
    reply = choices.set_once({**pending, "gapcheck.when": "off"}, env=env)
    assert reply["changed"] == {"gapcheck.when": {"old": None, "new": "off"}}
    claimed = choices.claim("run-000001", env=env)
    assert _answer(claimed, "flow.parallel") == ("2", "one-time")
    assert _answer(claimed, "gapcheck.when") == ("off", "one-time")


def test_invalid_stored_setting_fails_closed(env: dict[str, str]) -> None:
    choices.set_settings({"app.theme": "dark", "worker.network": "on"}, env=env)
    _raw(env, "UPDATE settings SET value = '\"purple\"' WHERE key = 'app.theme'")
    reply = choices.read(request={"single.writer_as": "subagent"}, env=env)
    assert reply["source_error"] is True
    assert reply["menu"] is None
    assert any("app.theme" in error for error in reply["errors"])
    assert {a["layer"] for a in reply["answers"].values()} == {"default"}
    assert _answer(reply, "worker.network") == ("off", "default")


@pytest.mark.parametrize("key", ["notify.run_finished", "notify.run_failed"])
def test_removed_notification_keys_are_refused(key: str) -> None:
    for value in ("on", "off"):
        with pytest.raises(choices.InvalidChoiceError, match="unknown key"):
            choices.validate_value(key, value)


def test_stored_removed_key_is_reported_like_an_unknown_key(
    env: dict[str, str],
) -> None:
    choices.set_settings({"worker.network": "on"}, env=env)
    _raw(
        env,
        "INSERT INTO settings (key, value) VALUES ('notify.run_failed', ?)",
        '"on"',
    )
    reply = choices.read(env=env)
    assert reply["source_error"] is True
    assert any("notify.run_failed" in error for error in reply["errors"])
    assert any("unknown key" in error for error in reply["errors"])


@pytest.mark.parametrize("stored", ["not json", "[1]", '{"terminal": "x"}'])
def test_invalid_stored_once_fails_closed(env: dict[str, str], stored: str) -> None:
    choices.set_once({"single.writer": "ask"}, env=env)
    _raw(env, "UPDATE once SET value = ?", stored)
    reply = choices.read(env=env)
    assert reply["source_error"] is True
    assert reply["menu"] is None
    assert reply["errors"]


def test_invalid_claim_copy_fails_closed(env: dict[str, str]) -> None:
    choices.set_once({"single.writer": "ask"}, env=env)
    choices.claim("run-000001", env=env)
    _raw(env, 'UPDATE claims SET copy = \'{"single.writer": "zz"}\'')
    reply = choices.read("run-000001", env=env)
    assert reply["source_error"] is True
    assert reply["claim"] == {"id": "run-000001", "status": "claimed"}
    assert _answer(reply, "single.writer") == ("ask", "default")


# Claims


@pytest.mark.parametrize("loaded", ["0.0.0", "0.12.0", "0.13.0", "1.0.0"])
def test_claim_compares_skill_versions(
    env: dict[str, str], tmp_path: Path, loaded: str
) -> None:
    installed = tmp_path / "installed"
    installed.mkdir()
    (installed / "SKILL.md").write_text(
        "---\nname: ember\n---\nSkill version: 0.13.0\n"
    )
    link = skill.link_path(env)
    link.parent.mkdir(parents=True)
    link.symlink_to(installed)
    choices.set_once({"single.writer_as": "subagent"}, env=env, now=T0)

    reply = choices.claim("run-000001", skill_version=loaded, env=env, now=T0)

    assert reply["skill"] == ("current" if loaded == "0.13.0" else "stale")
    assert reply["loaded_skill_version"] == loaded
    assert reply["installed_skill_version"] == "0.13.0"
    assert reply["claim"]["status"] == "claimed"
    assert _answer(reply, "single.writer_as") == ("subagent", "one-time")
    assert choices.snapshot(env=env, now=T0)["once"] is None


def test_claim_rechecks_skill_on_retry(env: dict[str, str], tmp_path: Path) -> None:
    installed = tmp_path / "installed"
    installed.mkdir()
    text = "---\nname: ember\n---\nSkill version: {}\n"
    document = installed / "SKILL.md"
    document.write_text(text.format("0.12.0"))
    link = skill.link_path(env)
    link.parent.mkdir(parents=True)
    link.symlink_to(installed)
    choices.set_once({"single.writer_as": "subagent"}, env=env, now=T0)
    first = choices.claim("run-000001", skill_version="0.12.0", env=env, now=T0)
    assert first["skill"] == "current"
    choices.set_once({"single.writer_as": "cli"}, env=env, now=T0)
    generation = _generation(env)
    document.write_text(text.format("0.13.0"))

    retry = choices.claim("run-000001", skill_version="0.12.0", env=env, now=T0)

    assert retry["skill"] == "stale"
    assert retry["installed_skill_version"] == "0.13.0"
    assert retry["generation"] == generation
    assert retry["claim"]["status"] == "claimed"
    assert _answer(retry, "single.writer_as") == ("subagent", "one-time")
    assert choices.snapshot(env=env, now=T0)["once"]["values"] == {
        "single.writer_as": "cli"
    }
    link.unlink()
    unknown = choices.claim("run-000001", skill_version="0.12.0", env=env, now=T0)
    assert unknown["skill"] == "unknown"
    assert unknown["claim"]["status"] == "claimed"


def test_unknown_skill_does_not_prevent_claim(env: dict[str, str]) -> None:
    choices.set_once({"single.writer_as": "subagent"}, env=env, now=T0)
    reply = choices.claim("run-000001", skill_version="0.12.0", env=env, now=T0)
    assert reply["skill"] == "unknown"
    assert reply["loaded_skill_version"] == "0.12.0"
    assert reply["installed_skill_version"] is None
    assert reply["claim"]["status"] == "claimed"
    assert _answer(reply, "single.writer_as") == ("subagent", "one-time")
    assert choices.snapshot(env=env, now=T0)["once"] is None
    assert reply["source_error"] is False
    assert reply["errors"] == []


def test_claim_without_skill_skips_comparison(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def unexpected(env: object) -> None:
        pytest.fail("claim without a loaded version reads the skill")

    monkeypatch.setattr(skill, "installed_version", unexpected)
    reply = choices.claim("run-000001", env=env, now=T0)
    assert "skill" not in reply
    assert "loaded_skill_version" not in reply
    assert "installed_skill_version" not in reply


@pytest.mark.parametrize("loaded", ["", "0.12", "v0.12.0", "0.12.0\n", "01.2.3"])
def test_invalid_skill_version_leaves_pending_once_unchanged(
    env: dict[str, str], loaded: str
) -> None:
    choices.set_once({"single.writer_as": "subagent"}, env=env, now=T0)
    before = choices.snapshot(env=env, now=T0)
    with pytest.raises(choices.InvalidChoiceError, match="--skill"):
        choices.claim("run-000001", skill_version=loaded, env=env, now=T0)
    assert choices.snapshot(env=env, now=T0) == before
    assert choices.read("run-000001", env=env, now=T0)["claim"]["status"] == "unknown"


def test_claim_with_pending_once(env: dict[str, str]) -> None:
    choices.set_once({"single.writer_as": "subagent"}, env=env, now=T0)
    reply = choices.claim("run-000001", env=env, now=T0 + 1)
    assert reply["claim"] == {"id": "run-000001", "status": "claimed"}
    assert _answer(reply, "single.writer_as") == ("subagent", "one-time")
    assert choices.snapshot(env=env, now=T0 + 2)["once"] is None
    reply = choices.read("run-000001", env=env, now=T0 + 2)
    assert _answer(reply, "single.writer_as") == ("subagent", "one-time")


def test_claim_without_pending_once(env: dict[str, str]) -> None:
    choices.set_settings({"single.writer_as": "subagent"}, env=env)
    reply = choices.claim("run-000001", env=env)
    assert reply["claim"] == {"id": "run-000001", "status": "none"}
    assert _answer(reply, "single.writer_as") == ("subagent", "setting")


def test_claim_retry_writes_nothing_and_keeps_newer_once(
    env: dict[str, str],
) -> None:
    choices.set_once({"single.writer_as": "subagent"}, env=env, now=T0)
    choices.claim("run-000001", env=env, now=T0)
    choices.set_once({"single.writer_as": "cli"}, env=env, now=T0 + 10)
    generation = _generation(env)
    reply = choices.claim("run-000001", env=env, now=T0 + 20)
    assert reply["claim"]["status"] == "claimed"
    assert _answer(reply, "single.writer_as") == ("subagent", "one-time")
    assert reply["generation"] == generation
    once = choices.snapshot(env=env, now=T0 + 20)["once"]
    assert once["values"] == {"single.writer_as": "cli"}


def test_claim_retry_of_none_stays_none(env: dict[str, str]) -> None:
    choices.claim("run-000001", env=env)
    choices.set_once({"single.writer_as": "subagent"}, env=env)
    reply = choices.claim("run-000001", env=env)
    assert reply["claim"]["status"] == "none"
    assert choices.snapshot(env=env)["once"] is not None


def test_read_of_unknown_id_is_unknown_and_defaults(env: dict[str, str]) -> None:
    choices.set_settings({"single.writer_as": "subagent"}, env=env)
    reply = choices.read(
        "run-000009", request={"single.reviewer_as": "subagent"}, env=env
    )
    assert reply["claim"] == {"id": "run-000009", "status": "unknown"}
    assert {a["layer"] for a in reply["answers"].values()} == {"default"}


def test_finish_marks_gone_and_is_idempotent(env: dict[str, str]) -> None:
    choices.set_once({"single.writer_as": "subagent"}, env=env)
    choices.claim("run-000001", env=env)
    generation = _generation(env)
    reply = choices.finish("run-000001", env=env)
    assert reply == {
        "claim": {"id": "run-000001", "status": "gone", "was": "claimed"},
        "generation": generation,
        "errors": [],
    }
    again = choices.finish("run-000001", env=env)
    assert again["generation"] == generation
    assert again["claim"]["was"] == "gone"
    reply = choices.read(
        "run-000001", request={"single.reviewer_as": "subagent"}, env=env
    )
    assert reply["claim"]["status"] == "gone"
    assert {a["layer"] for a in reply["answers"].values()} == {"default"}
    assert choices.claim("run-000001", env=env)["claim"]["status"] == "gone"


def test_finish_of_unknown_id_records_gone(env: dict[str, str]) -> None:
    reply = choices.finish("run-000002", env=env)
    assert reply["claim"]["status"] == "gone"
    assert reply["claim"]["was"] == "unknown"
    assert reply["generation"] == 0
    assert choices.read("run-000002", env=env)["claim"]["status"] == "gone"
    choices.set_once({"single.writer_as": "subagent"}, env=env)
    assert choices.claim("run-000002", env=env)["claim"]["status"] == "gone"
    assert choices.snapshot(env=env)["once"] is not None


def test_finish_reports_a_claim_without_a_choice(env: dict[str, str]) -> None:
    choices.claim("run-000003", env=env)
    assert choices.finish("run-000003", env=env)["claim"]["was"] == "none"


def test_finish_reports_an_expired_claim_as_gone(env: dict[str, str]) -> None:
    choices.set_once({"single.writer_as": "subagent"}, env=env, now=1000.0)
    choices.claim("run-000004", env=env, now=1000.0)
    reply = choices.finish("run-000004", env=env, now=1000.0 + choices.CLAIM_TTL)
    assert reply["claim"] == {"id": "run-000004", "status": "gone", "was": "gone"}


@pytest.mark.parametrize(
    "bad_id",
    ["../escape", "short", "Run-000001", "run-000001\n", "-run-00001", "a" * 65],
)
def test_bad_ids_are_refused(env: dict[str, str], bad_id: str) -> None:
    with pytest.raises(choices.InvalidChoiceError):
        choices.read(bad_id, env=env)
    with pytest.raises(choices.InvalidChoiceError):
        choices.claim(bad_id, env=env)
    with pytest.raises(choices.InvalidChoiceError):
        choices.finish(bad_id, env=env)
    assert not _db_path(env).exists()


@pytest.mark.parametrize("good_id", ["abcdef", "0" * 64, "run-1-2-3"])
def test_good_ids_are_accepted(env: dict[str, str], good_id: str) -> None:
    assert choices.claim(good_id, env=env)["claim"]["status"] == "none"


# Expiry


def test_once_expires_at_exactly_24_hours(env: dict[str, str]) -> None:
    choices.set_once({"single.writer_as": "subagent"}, env=env, now=T0)
    snap = choices.snapshot(env=env, now=T0 + DAY - 0.5)
    assert snap["once"] == {
        "values": {"single.writer_as": "subagent"},
        "set_at": T0,
        "expires_at": T0 + DAY,
    }
    assert choices.snapshot(env=env, now=T0 + DAY)["once"] is None
    reply = choices.claim("run-000001", env=env, now=T0 + DAY)
    assert reply["claim"]["status"] == "none"
    assert reply["generation"] == snap["generation"]


def test_once_just_before_expiry_is_claimed(env: dict[str, str]) -> None:
    choices.set_once({"single.writer_as": "subagent"}, env=env, now=T0)
    reply = choices.claim("run-000001", env=env, now=T0 + DAY - 0.5)
    assert reply["claim"]["status"] == "claimed"


def test_expiry_is_projected_by_reads_and_stored_by_next_write(
    env: dict[str, str],
) -> None:
    choices.set_once({"single.writer_as": "subagent"}, env=env, now=T0)
    generation = _generation(env)
    assert choices.snapshot(env=env, now=T0 + DAY)["generation"] == generation
    reply = choices.set_settings({}, env=env, now=T0 + DAY)
    assert reply["generation"] == generation
    conn = sqlite3.connect(_db_path(env))
    assert conn.execute("SELECT count(*) FROM once").fetchone()[0] == 0
    conn.close()


def test_claim_expires_at_exactly_7_days(env: dict[str, str]) -> None:
    choices.set_once({"single.writer_as": "subagent"}, env=env, now=T0)
    choices.claim("run-000001", env=env, now=T0)
    week = 7 * DAY
    before = choices.read("run-000001", env=env, now=T0 + week - 0.5)
    assert before["claim"]["status"] == "claimed"
    assert choices.snapshot(env=env, now=T0 + week - 0.5)["claims"] == [
        {"id": "run-000001", "at": T0}
    ]
    after = choices.read("run-000001", env=env, now=T0 + week)
    assert after["claim"]["status"] == "gone"
    assert after["generation"] == before["generation"]
    assert _answer(after, "single.writer_as") == ("cli", "default")
    assert choices.snapshot(env=env, now=T0 + week)["claims"] == []
    generation = _generation(env)
    choices.clear_once(env=env, now=T0 + week)
    assert _generation(env) == generation
    conn = sqlite3.connect(_db_path(env))
    row = conn.execute("SELECT status, copy FROM claims").fetchone()
    conn.close()
    assert row == ("gone", None)


# Generation


def test_reads_never_write(env: dict[str, str]) -> None:
    choices.set_once({"single.writer_as": "subagent"}, env=env, now=T0)
    choices.claim("run-000001", env=env, now=T0)
    path = _db_path(env)
    conn = sqlite3.connect(path)
    before = conn.execute("SELECT * FROM meta ORDER BY key").fetchall()
    conn.close()
    choices.read(env=env, now=T0 + 30 * DAY)
    choices.read("run-000001", env=env, now=T0 + 30 * DAY)
    choices.read("run-000002", env=env, now=T0 + 30 * DAY)
    choices.snapshot(env=env, now=T0 + 30 * DAY)
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT * FROM meta ORDER BY key").fetchall() == before
    assert conn.execute("SELECT status FROM claims").fetchall() == [("claimed",)]
    assert conn.execute("SELECT count(*) FROM claims").fetchone()[0] == 1
    conn.close()


def test_generation_rises_for_settings_and_once_writes(env: dict[str, str]) -> None:
    assert choices.set_settings({"app.theme": "dark"}, env=env)["generation"] == 1
    reply = choices.set_settings(
        {"app.theme": "light", "worker.network": "on"}, env=env
    )
    assert reply["generation"] == 2
    assert choices.set_once({"single.writer": "ask"}, env=env)["generation"] == 3
    assert choices.claim("run-000001", env=env)["generation"] == 4
    assert choices.claim("run-000002", env=env)["generation"] == 4
    assert choices.read("run-000002", env=env)["generation"] == 4
    assert choices.finish("run-000002", env=env)["generation"] == 4
    assert choices.clear_settings(["app.theme"], env=env)["generation"] == 5
    choices.set_once({"single.writer": "ask"}, env=env)
    assert choices.clear_once(env=env)["generation"] == 7


def test_no_op_writes_keep_the_generation(env: dict[str, str]) -> None:
    choices.set_settings({"app.theme": "dark"}, env=env)
    assert choices.set_settings({"app.theme": "dark"}, env=env)["generation"] == 1
    assert choices.set_settings({}, env=env)["generation"] == 1
    assert choices.clear_settings(["worker.network"], env=env)["generation"] == 1
    assert choices.clear_once(env=env)["generation"] == 1
    choices.finish("run-000001", env=env)
    assert choices.finish("run-000001", env=env)["generation"] == 1
    choices.claim("run-000003", env=env)
    assert choices.claim("run-000003", env=env)["generation"] == 1


def test_replacing_once_with_the_same_values_raises_generation(
    env: dict[str, str],
) -> None:
    values = {"single.writer": "ask"}
    assert choices.set_once(values, env=env, now=T0)["generation"] == 1
    assert choices.set_once(values, env=env, now=T0)["generation"] == 2


def test_consuming_once_refuses_a_save_with_the_old_generation(
    env: dict[str, str],
) -> None:
    generation = choices.set_once({"single.writer": "ask"}, env=env)["generation"]
    assert choices.claim("run-000001", env=env)["generation"] == generation + 1
    with pytest.raises(db.StaleGenerationError):
        choices.set_settings({"app.theme": "dark"}, generation, env=env)
    assert choices.snapshot(env=env)["settings"] == {}


def test_existing_database_keeps_its_generation(env: dict[str, str]) -> None:
    choices.set_settings({"app.theme": "dark"}, env=env)
    _raw(env, "UPDATE meta SET value = '42' WHERE key = 'generation'")
    assert choices.snapshot(env=env)["generation"] == 42
    assert choices.claim("run-000001", env=env)["generation"] == 42
    assert choices.finish("run-000001", env=env)["generation"] == 42
    reply = choices.set_settings({"app.theme": "light"}, 42, env=env)
    assert reply["generation"] == 43


def test_stale_generation_changes_nothing(env: dict[str, str]) -> None:
    choices.set_settings({"app.theme": "dark"}, env=env)
    writes = [
        lambda: choices.set_settings({"app.theme": "light"}, 0, env=env),
        lambda: choices.clear_settings(["app.theme"], 0, env=env),
        lambda: choices.set_once({"single.writer": "ask"}, 0, env=env),
        lambda: choices.clear_once(0, env=env),
        lambda: choices.claim("run-000001", expect_generation=0, env=env),
        lambda: choices.finish("run-000001", expect_generation=0, env=env),
    ]
    for write in writes:
        with pytest.raises(db.StaleGenerationError) as info:
            write()
        assert info.value.exit_code == 75
    snap = choices.snapshot(env=env)
    assert snap["generation"] == 1
    assert snap["settings"] == {"app.theme": "dark"}
    assert snap["once"] is None
    assert choices.read("run-000001", env=env)["claim"]["status"] == "unknown"
    reply = choices.set_settings({"app.theme": "light"}, 1, env=env)
    assert reply["generation"] == 2


def test_expect_generation_refuses_bool(env: dict[str, str]) -> None:
    with pytest.raises(choices.InvalidChoiceError):
        choices.set_settings({"app.theme": "dark"}, True, env=env)  # pyrefly: ignore
    assert not _db_path(env).exists()


def test_set_once_replaces_whole_and_needs_a_value(env: dict[str, str]) -> None:
    choices.set_once({"single.writer_as": "subagent"}, env=env, now=T0)
    choices.set_once({"single.reviewer_as": "subagent"}, env=env, now=T0 + 5)
    once = choices.snapshot(env=env, now=T0 + 6)["once"]
    assert once["values"] == {"single.reviewer_as": "subagent"}
    assert once["set_at"] == T0 + 5
    with pytest.raises(choices.InvalidChoiceError):
        choices.set_once({}, env=env)


def test_snapshot_lists_allowed_values(env: dict[str, str]) -> None:
    choices.set_settings(
        {"shortlist.codex": ["gpt-5@high"], "app.theme": "dark"}, env=env
    )
    snap = choices.snapshot(env=env)
    assert snap["generation"] == 1
    assert snap["settings"] == {"shortlist.codex": ["gpt-5@high"], "app.theme": "dark"}
    assert snap["allowed"]["single.writer"] == {
        "values": ["ask", "auto", "codex:gpt-5"]
    }
    assert snap["allowed"]["app.theme"] == {"values": ["system", "light", "dark"]}
    assert "pattern" in snap["allowed"]["terminal"]
    assert "usage" not in snap["allowed"]["routing.pool"]["pattern"]
    assert snap["source_error"] is False
    assert snap["menu"]["single.writer"]["state"] == "ask"


def test_claimed_auto_policy_inherits_without_choosing_a_model(
    env: dict[str, str],
) -> None:
    pool = {"codex:gpt-5": {"usage": 10, "scores": {"reasoning": 86.4}}}
    choices.set_settings(
        {
            "shortlist.codex": ["gpt-5@high"],
            "single.reviewer": "codex:gpt-5",
            "routing.pool": pool,
        },
        env=env,
    )
    choices.set_once({"single.reviewer": "auto"}, env=env)
    claimed = choices.claim("route-claim", env=env)
    assert _answer(claimed, "single.reviewer") == ("auto", "one-time")
    assert _answer(choices.brief(claimed), "routing.pool") == (pool, "setting")
    row = claimed["menu"]["single.reviewer"]
    assert row["state"] == "auto" and row["model"] is None
    assert claimed["menu"]["gapcheck.reviewer"] == {**row, "same": True}
    assert claimed["menu"]["flow.reviewer"] == {**row, "same": True}
    assert choices.read(env=env)["menu"]["single.reviewer"]["model"] == "gpt-5"
    requested = choices.read(
        "route-claim", request={"single.reviewer": "codex:gpt-5"}, env=env
    )
    assert requested["menu"]["gapcheck.reviewer"]["model"] == "gpt-5"
    assert requested["menu"]["gapcheck.reviewer"]["effort"] == "high"


def test_routing_pool_checks_new_models_and_retains_unavailable_entries(
    env: dict[str, str],
) -> None:
    pool = {
        "codex:gpt-5": {"usage": 1, "scores": {"implementation": 0}},
        "opencode:openrouter/qwen": {"usage": 5, "scores": {}},
    }
    with pytest.raises(choices.InvalidChoiceError, match="not on the codex shortlist"):
        choices.set_settings({"routing.pool": pool}, env=env)
    choices.set_settings(
        {
            "shortlist.codex": ["gpt-5@low"],
            "shortlist.opencode": ["openrouter/qwen"],
            "routing.pool": pool,
        },
        env=env,
    )
    choices.set_settings({"shortlist.codex": ["gpt-5@high"]}, env=env)
    answers = choices.read(env=env)["answers"]
    rows = choices.routing_rows(answers, {"codex": True, "opencode": False})
    assert [(row["state"], row["effort"]) for row in rows] == [
        ("set", "high"),
        ("not connected", None),
    ]
    assert [row["scores"] for row in rows] == [{"implementation": 0}, {}]
    choices.set_settings({"shortlist.codex": []}, env=env)
    answers = choices.read(env=env)["answers"]
    assert choices.routing_rows(answers)[0]["state"] == "not shortlisted"
    remaining = {"codex:gpt-5": pool["codex:gpt-5"]}
    choices.set_settings({"routing.pool": remaining}, env=env)
    assert _answer(choices.read(env=env), "routing.pool") == (remaining, "setting")


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("[", "not valid JSON"),
        ('{"codex:gpt-5":{},"codex:gpt-5":{}}', "listed twice"),
        ('{"codex:gpt-5":{"scores":{"reasoning":1,"reasoning":2}}}', "listed twice"),
        ('{"gpt-5":{"usage":8,"scores":{}}}', "not <engine>:<model>"),
        ('{"codex:gpt-5":{"usage":1}}', "needs scores"),
        ('{"codex:gpt-5":{"usage":2.5,"scores":{}}}', "usage must be"),
        ('{"codex:gpt-5":{"usage":true,"scores":{}}}', "usage must be"),
        ('{"codex:gpt-5":{"usage":0,"scores":{}}}', "usage must be"),
        ('{"codex:gpt-5":{"usage":11,"scores":{}}}', "usage must be"),
        ('{"codex:gpt-5":{"usage":5,"scores":[]}}', "scores must be a JSON object"),
        ('{"codex:gpt-5":{"usage":5,"scores":{"latency":3}}}', "unknown capability"),
        ('{"codex:gpt-5":{"usage":5,"scores":{"reasoning":-1}}}', "score must be"),
        ('{"codex:gpt-5":{"usage":5,"scores":{"reasoning":101}}}', "score must be"),
        ('{"codex:gpt-5":{"usage":5,"scores":{"reasoning":true}}}', "score must be"),
        ('{"codex:gpt-5":{"usage":5,"scores":{"reasoning":null}}}', "score must be"),
        ('{"codex:gpt-5":{"usage":5,"scores":{"reasoning":NaN}}}', "score must be"),
        ('{"codex:gpt-5":{"usage":5,"scores":{},"notes":5}}', "notes must be text"),
    ],
)
def test_invalid_routing_pool_json(text: str, problem: str) -> None:
    with pytest.raises(choices.InvalidChoiceError, match=problem):
        choices.parse_value("routing.pool", text)


# Concurrency


def _run_together(count: int, target: Callable[[int], object]) -> list[object]:
    barrier = threading.Barrier(count)
    results: list[object] = [None] * count

    def run(index: int) -> None:
        barrier.wait()
        try:
            results[index] = target(index)
        except Exception as error:
            results[index] = error

    threads = [threading.Thread(target=run, args=(i,)) for i in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results


def test_two_concurrent_claims_of_one_once(env: dict[str, str]) -> None:
    choices.set_once({"single.writer_as": "subagent"}, env=env)
    results = _run_together(
        2, lambda i: choices.claim(f"run-00000{i}", env=env)["claim"]["status"]
    )
    assert sorted(str(r) for r in results) == ["claimed", "none"]


def test_two_concurrent_checked_writes(env: dict[str, str]) -> None:
    choices.set_settings({"app.theme": "dark"}, env=env)
    themes = ["light", "system"]
    results = _run_together(
        2, lambda i: choices.set_settings({"app.theme": themes[i]}, 1, env=env)
    )
    saved = [r for r in results if isinstance(r, dict)]
    stale = [r for r in results if isinstance(r, db.StaleGenerationError)]
    assert len(saved) == 1
    assert len(stale) == 1
    snap = choices.snapshot(env=env)
    assert snap["generation"] == 2
    assert snap["settings"]["app.theme"] == saved[0]["settings"]["app.theme"]


def test_concurrent_first_writes_create_one_database(env: dict[str, str]) -> None:
    keys = ["app.theme", "worker.network", "app.autostart", "terminal"]
    values = ["dark", "on", "off", "kitty"]
    results = _run_together(
        4, lambda i: choices.set_settings({keys[i]: values[i]}, env=env)
    )
    assert all(isinstance(r, dict) for r in results), results
    snap = choices.snapshot(env=env)
    assert snap["generation"] == 4
    assert snap["settings"] == dict(zip(keys, values, strict=True))


def test_check_id_refuses_non_strings() -> None:
    with pytest.raises(choices.InvalidChoiceError):
        choices.check_id(7)


def test_parse_value() -> None:
    assert choices.parse_value("shortlist.codex", "") == []
    assert choices.parse_value("shortlist.codex", "a@b,c@d") == ["a@b", "c@d"]
    assert choices.parse_value("benchmarks.lead_apps", "codex,claude") == [
        "codex",
        "claude",
    ]
    assert choices.parse_value("benchmarks.lead_apps", "") == []
    assert choices.parse_value("terminal", "kitty -e") == "kitty -e"
    with pytest.raises(choices.InvalidChoiceError):
        choices.parse_value("nope", "x")


@pytest.mark.parametrize(("name", "value"), VALID)
def test_value_text_is_read_back_by_parse_value(name: str, value: object) -> None:
    assert choices.parse_value(name, choices.value_text(name, value)) == value


def test_value_text_keeps_a_comma_in_a_path() -> None:
    text = choices.value_text("sandbox.read", ["/srv/a,b", "/opt"])
    assert choices.parse_value("sandbox.read", text) == ["/srv/a,b", "/opt"]


def test_writes_report_changed_keys_and_the_commands_that_undo_them(
    env: dict[str, str],
) -> None:
    choices.set_settings(
        {"shortlist.claude": ["opus@medium"], "app.theme": "light"}, env=env
    )
    reply = choices.set_settings(
        {"app.theme": "dark", "flow.parallel": "2", "shortlist.claude": []}, env=env
    )
    assert reply["changed"] == {
        "app.theme": {"old": "light", "new": "dark"},
        "flow.parallel": {"old": None, "new": "2"},
        "shortlist.claude": {"old": ["opus@medium"], "new": []},
    }
    assert reply["undo"] == [
        "emb choices --set app.theme=light --set shortlist.claude=opus@medium",
        "emb choices --clear flow.parallel",
    ]
    same = choices.set_settings({"app.theme": "dark"}, env=env)
    assert same["changed"] == {}
    assert same["undo"] == []
    cleared = choices.clear_settings(["app.theme", "app.autostart"], env=env)
    assert cleared["changed"] == {"app.theme": {"old": "dark", "new": None}}
    assert cleared["undo"] == ["emb choices --set app.theme=dark"]


def test_undo_is_none_when_the_old_value_left_its_shortlist(
    env: dict[str, str],
) -> None:
    choices.set_settings(
        {
            "shortlist.claude": ["opus@medium", "sonnet@high"],
            "panel.members": ["claude:opus", "claude:sonnet"],
        },
        env=env,
    )
    choices.set_settings({"shortlist.claude": ["opus@medium"]}, env=env)
    reply = choices.set_settings({"panel.members": ["claude:opus"]}, env=env)
    assert reply["changed"] == {
        "panel.members": {
            "old": ["claude:opus", "claude:sonnet"],
            "new": ["claude:opus"],
        }
    }
    assert reply["undo"] is None


def test_undo_is_none_when_a_read_folder_is_now_refused(
    env: dict[str, str], tmp_path: Path
) -> None:
    folder = tmp_path / "later" / "ember"
    folder.mkdir(parents=True)
    choices.set_settings({"sandbox.read": [str(folder)]}, env=env)
    moved = {**env, "XDG_STATE_HOME": str(folder.parent)}
    reply = choices.clear_settings(["sandbox.read"], env=moved)
    assert reply["changed"]["sandbox.read"]["old"] == [str(folder)]
    assert reply["undo"] is None


def test_a_stored_read_folder_that_is_no_path_can_be_cleared(
    env: dict[str, str],
) -> None:
    choices.set_settings({"app.theme": "dark"}, env=env)
    _raw(
        env,
        "INSERT INTO settings (key, value) VALUES ('sandbox.read', ?)",
        json.dumps(["/data/a\0b"]),
    )
    reply = choices.clear_settings(["sandbox.read"], env=env)
    assert reply["changed"]["sandbox.read"]["new"] is None
    assert reply["undo"] is None
    with pytest.raises(choices.InvalidChoiceError, match="cannot be resolved"):
        choices.set_settings({"sandbox.read": ["/data/a\0b"]}, env=env)


def test_a_write_that_changes_nothing_has_nothing_to_undo(
    env: dict[str, str],
) -> None:
    choices.set_settings({"app.theme": "dark"}, env=env)
    _raw(env, "INSERT INTO settings (key, value) VALUES ('provider.fallback', '7')")
    reply = choices.clear_settings(["app.autostart"], env=env)
    assert reply["changed"] == {}
    assert reply["undo"] == []


def test_undo_restores_a_shortlist_and_the_row_that_used_it(
    env: dict[str, str],
) -> None:
    before = choices.set_settings(
        {
            "shortlist.claude": ["opus@medium", "sonnet@high"],
            "panel.members": ["claude:opus", "claude:sonnet"],
        },
        env=env,
    )
    reply = choices.set_settings(
        {"shortlist.claude": ["opus@medium"], "panel.members": ["claude:opus"]},
        env=env,
    )
    [command] = reply["undo"]
    pairs = [word.partition("=") for word in shlex.split(command) if "=" in word]
    restored = choices.set_settings(
        {name: choices.parse_value(name, text) for name, _, text in pairs}, env=env
    )
    assert restored["settings"] == before["settings"]


@pytest.mark.parametrize("stored", ["{", "[1]", '"purple"'])
def test_replacing_an_invalid_stored_value_saves_without_an_undo(
    env: dict[str, str], stored: str
) -> None:
    choices.set_settings({"benchmarks.lead_apps": ["codex"]}, env=env)
    _raw(
        env,
        "UPDATE settings SET value = ? WHERE key = 'benchmarks.lead_apps'",
        stored,
    )
    reply = choices.set_settings({"benchmarks.lead_apps": ["claude"]}, env=env)
    assert reply["settings"] == {"benchmarks.lead_apps": ["claude"]}
    assert reply["changed"]["benchmarks.lead_apps"]["new"] == ["claude"]
    # Text that is not JSON reads as unset, so its undo is a clear.
    clear = ["emb choices --clear benchmarks.lead_apps"]
    assert reply["undo"] == (clear if stored == "{" else None)


def test_once_writes_report_the_choice_they_replace(env: dict[str, str]) -> None:
    first = choices.set_once({"flow.parallel": "2"}, env=env, now=T0)
    assert first["changed"] == {"flow.parallel": {"old": None, "new": "2"}}
    assert first["undo"] == ["emb choices --clear-once"]
    second = choices.set_once({"gapcheck.when": "off"}, env=env, now=T0 + 1)
    assert second["changed"] == {
        "flow.parallel": {"old": "2", "new": None},
        "gapcheck.when": {"old": None, "new": "off"},
    }
    assert second["undo"] == ["emb choices --once flow.parallel=2"]
    cleared = choices.clear_once(env=env, now=T0 + 2)
    assert cleared["changed"] == {"gapcheck.when": {"old": "off", "new": None}}
    assert cleared["undo"] == ["emb choices --once gapcheck.when=off"]


def test_an_expired_once_is_not_reported_as_replaced(env: dict[str, str]) -> None:
    choices.set_once({"flow.parallel": "2"}, env=env, now=T0)
    reply = choices.set_once({"gapcheck.when": "off"}, env=env, now=T0 + DAY)
    assert reply["changed"] == {"gapcheck.when": {"old": None, "new": "off"}}
    assert reply["undo"] == ["emb choices --clear-once"]


def test_reply_is_json_serialisable(env: dict[str, str]) -> None:
    choices.set_once({"single.writer": "ask"}, env=env)
    json.dumps(choices.claim("run-000001", env=env))
    json.dumps(choices.snapshot(env=env))


def _claim_in_process(
    env: dict[str, str],
    run_id: str,
    barrier: Any,  # noqa: ANN401
    results: Any,  # noqa: ANN401
) -> None:
    barrier.wait()
    try:
        results.put(choices.claim(run_id, env=env)["claim"]["status"])
    except Exception as error:
        results.put(repr(error))


def _claim_in_processes(env: dict[str, str], count: int) -> list[str]:
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(count)
    results = context.Queue()
    processes = [
        context.Process(
            target=_claim_in_process, args=(env, f"run-{i:06d}", barrier, results)
        )
        for i in range(count)
    ]
    for process in processes:
        process.start()
    statuses = [results.get(timeout=60) for _ in processes]
    for process in processes:
        process.join(timeout=60)
    return statuses


def test_first_claims_from_processes_on_a_new_database(
    env: dict[str, str],
) -> None:
    assert not _db_path(env).exists()
    assert _claim_in_processes(env, 6) == ["none"] * 6
    assert _generation(env) == 0


def test_claims_from_processes_take_a_pending_once_once(
    env: dict[str, str],
) -> None:
    choices.set_once({"single.writer_as": "subagent"}, env=env)
    statuses = _claim_in_processes(env, 6)
    assert sorted(statuses) == ["claimed"] + ["none"] * 5
    assert _generation(env) == 2


# An invalid pending once


def _store_invalid_once(env: dict[str, str]) -> None:
    choices.set_once({"single.writer": "ask"}, env=env)
    _raw(env, "UPDATE once SET value = ?", '{"single.writer": "zz"}')


def test_invalid_pending_once_does_not_affect_runs_with_a_record(
    env: dict[str, str],
) -> None:
    choices.set_settings({"app.theme": "dark"}, env=env)
    choices.set_once({"single.writer_as": "subagent"}, env=env)
    choices.claim("run-000001", env=env)
    choices.claim("run-000002", env=env)
    _store_invalid_once(env)
    for reply in (
        choices.read("run-000001", env=env),
        choices.claim("run-000001", env=env),
    ):
        assert reply["source_error"] is False
        assert reply["claim"]["status"] == "claimed"
        assert _answer(reply, "single.writer_as") == ("subagent", "one-time")
        assert _answer(reply, "app.theme") == ("dark", "setting")
    reply = choices.read("run-000002", env=env)
    assert reply["source_error"] is False
    assert reply["claim"]["status"] == "none"
    assert _answer(reply, "app.theme") == ("dark", "setting")


def test_invalid_pending_once_fails_closed_where_it_is_read(
    env: dict[str, str],
) -> None:
    choices.set_settings({"app.theme": "dark"}, env=env)
    _store_invalid_once(env)
    assert choices.read(env=env)["source_error"] is True
    assert choices.snapshot(env=env)["source_error"] is True
    generation = _generation(env)
    reply = choices.claim("run-000003", env=env)
    assert reply["source_error"] is True
    assert reply["claim"] == {"id": "run-000003", "status": "unknown"}
    assert _answer(reply, "app.theme") == ("system", "default")
    assert reply["generation"] == generation
    conn = sqlite3.connect(_db_path(env))
    assert conn.execute("SELECT count(*) FROM once").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM claims").fetchone()[0] == 0
    conn.close()


# Engine status in the menu


def _engine_cache(env: dict[str, str], connected: dict[str, bool]) -> None:
    def entry(engine: str) -> dict[str, Any]:
        ok = connected.get(engine, True)
        return status.EngineStatus(
            engine=engine,
            state=status.CONNECTED if ok else status.NOT_SIGNED_IN,
            reason=None if ok else "signed out",
            installed=True,
            binary=f"/usr/bin/{engine}",
            version="1",
            signed_in=ok,
            connected=ok,
            requirements=(),
            checked_at=T0,
        ).to_json()

    payload = {"engines": {engine: entry(engine) for engine in status.ENGINES}}
    status.save_cache_file(status.cache_path(env), payload, env)


def _codex_writer(env: dict[str, str], shortlist: list[str]) -> None:
    choices.set_settings(
        {"shortlist.codex": shortlist, "single.writer": "codex:gpt-5"}, env=env
    )


def test_menu_row_not_connected(env: dict[str, str]) -> None:
    _codex_writer(env, ["gpt-5@high"])
    _engine_cache(env, {"codex": False})
    row = choices.read(env=env)["menu"]["single.writer"]
    assert row["state"] == "not connected"
    assert row["reason"] == "codex is not connected"
    assert row["engine"] == "codex"
    assert row["model"] == "gpt-5"


def test_not_connected_comes_before_not_shortlisted(env: dict[str, str]) -> None:
    _codex_writer(env, ["gpt-5@high"])
    choices.set_settings({"shortlist.codex": ["o3@low"]}, env=env)
    _engine_cache(env, {"codex": False})
    row = choices.read(env=env)["menu"]["single.writer"]
    assert row["state"] == "not connected"


def test_engine_off_comes_before_not_connected(env: dict[str, str]) -> None:
    _codex_writer(env, ["gpt-5@high"])
    choices.set_settings({"engine.codex": "off"}, env=env)
    _engine_cache(env, {"codex": False})
    row = choices.read(env=env)["menu"]["single.writer"]
    assert row["state"] == "engine off"


def test_connected_engine_stays_set(env: dict[str, str]) -> None:
    _codex_writer(env, ["gpt-5@high"])
    _engine_cache(env, {"claude": False})
    row = choices.read(env=env)["menu"]["single.writer"]
    assert row["state"] == "set"
    assert row["effort"] == "high"


@pytest.mark.parametrize("content", [None, "{broken", '{"engines": {}}'])
def test_missing_or_invalid_engine_cache_changes_nothing(
    env: dict[str, str], content: str | None
) -> None:
    _codex_writer(env, ["gpt-5@high"])
    path = status.cache_path(env)
    if content is not None:
        path.parent.mkdir(parents=True)
        path.write_text(content)
    row = choices.read(env=env)["menu"]["single.writer"]
    assert row["state"] == "set"
    if content is None:
        assert not path.exists()


def test_menu_never_runs_engines(env: dict[str, str], tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    stub = Path(env["PATH"]) / "codex"
    stub.write_text(f"#!/bin/sh\necho ran > {marker}\n")
    stub.chmod(0o755)
    _codex_writer(env, ["gpt-5@high"])
    choices.read(env=env)
    choices.snapshot(env=env)
    assert not marker.exists()
    assert not status.cache_path(env).exists()


def test_snapshot_menu_reports_not_connected(env: dict[str, str]) -> None:
    _codex_writer(env, ["gpt-5@high"])
    _engine_cache(env, {"codex": False})
    row = choices.snapshot(env=env)["menu"]["single.writer"]
    assert row["state"] == "not connected"


def test_opencode_shortlist_takes_tilde_provider_ids(tmp_path: Path) -> None:
    env = {"HOME": str(tmp_path), "XDG_CONFIG_HOME": str(tmp_path / "config")}
    choices.set_settings(
        {
            "shortlist.opencode": ["~anthropic/claude-opus-latest@high"],
            "single.writer": "opencode:~anthropic/claude-opus-latest",
        },
        env=env,
    )
    answers = choices.read(env=env)["answers"]
    assert answers["single.writer"]["value"] == "opencode:~anthropic/claude-opus-latest"


def test_multi_runs_as_default(env: dict[str, str]) -> None:
    reply = choices.read(env=env)
    assert reply["menu"]["multi.runs_as"] == {
        "value": "ask",
        "state": "ask",
        "reason": "asks at each run",
    }
    assert choices.MENU_KEYS == ("single.writer", "single.reviewer")
    assert choices.allowed_values(reply["answers"])["multi.runs_as"] == {
        "values": ["ask", "flow", "workflow"],
    }


def test_multi_runs_as_layers(env: dict[str, str]) -> None:
    choices.set_settings({"multi.runs_as": "flow"}, env=env)
    assert choices.read(env=env)["menu"]["multi.runs_as"] == {
        "value": "flow",
        "state": "set",
        "reason": None,
    }
    choices.set_once({"multi.runs_as": "workflow"}, env=env)
    claimed = choices.claim("flow-choice-123", env=env)
    assert claimed["menu"]["multi.runs_as"]["value"] == "workflow"
    assert (
        choices.read(id="flow-choice-123", env=env)["answers"]["multi.runs_as"]["layer"]
        == "one-time"
    )
    requested = choices.read(
        id="flow-choice-123", request={"multi.runs_as": "ask"}, env=env
    )
    assert requested["menu"]["multi.runs_as"]["state"] == "ask"
    choices.finish("flow-choice-123", env=env)
    assert choices.read(env=env)["menu"]["multi.runs_as"]["value"] == "flow"


def test_multi_runs_as_invalid(env: dict[str, str]) -> None:
    with pytest.raises(choices.InvalidChoiceError):
        choices.set_settings({"multi.runs_as": "panel"}, env=env)
    with pytest.raises(choices.InvalidChoiceError):
        choices.set_once({"multi.runs_as": "panel"}, env=env)


def test_flow_plan_schema_agreement(env: dict[str, str]) -> None:
    from ember.flows import plan

    schema = json.loads(plan.schema_text())
    assert schema["$id"] == "ember/flow-plan/1"
    assert schema["required"] == ["dir", "tasks"]
    assert schema["properties"]["tasks"]["minItems"] == 1
    assert schema["additionalProperties"] is False
    definitions = schema["$defs"]
    assert definitions["task"]["required"] == ["id", "subject", "task", "files"]
    assert definitions["task"]["additionalProperties"] is False
    assert definitions["worker"]["required"] == ["engine", "model"]
    assert definitions["worker"]["additionalProperties"] is False
    assert definitions["worker"]["properties"]["engine"]["enum"] == list(status.ENGINES)
    fields = definitions["task"]["properties"]
    assert fields["id"]["pattern"] == "^" + plan.TASK_ID + r"$(?![\s\S])"
    assert fields["subject"]["maxLength"] == plan.SUBJECT_LIMIT
    for key, minimum, maximum in (("rounds", 0, 3), ("parallel", 1, 8)):
        assert schema["properties"][key]["minimum"] == minimum
        assert schema["properties"][key]["maximum"] == maximum


@pytest.fixture
def panel_env(tmp_path: Path) -> dict[str, str]:
    from runs.stub_engine import make_env  # pyrefly: ignore[missing-import]

    return make_env(tmp_path)


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("codex:gpt-6-astra", "not a list of strings"),
        ([1], "not a list of strings"),
        (["bad"], "not <engine>:<model>"),
        (["ask"], "not <engine>:<model>"),
        (["codex:gpt-6-astra@low"], "not <engine>:<model>"),
        (["codex:gpt-6-astra"] * 2, "listed more than once"),
        ([f"codex:model-{n}" for n in range(9)], "at most 8 members"),
    ],
)
def test_panel_members_invalid(value: object, message: str) -> None:
    with pytest.raises(choices.InvalidChoiceError, match=message):
        choices.validate_value("panel.members", value)


@pytest.mark.parametrize("once", [False, True])
def test_panel_members_must_be_shortlisted(
    panel_env: dict[str, str], once: bool
) -> None:
    save = choices.set_once if once else choices.set_settings
    with pytest.raises(
        choices.InvalidChoiceError,
        match="panel.members: other is not on the codex shortlist",
    ):
        save({"panel.members": ["codex:other"]}, env=panel_env)


def test_panel_members_read_reply_and_allowed(panel_env: dict[str, str]) -> None:
    choices.set_settings(
        {
            "shortlist.opencode": ["vendor/model:free"],
            "panel.members": ["codex:gpt-5", "opencode:vendor/model:free"],
        },
        env=panel_env,
    )
    reply = choices.read(env=panel_env)
    assert list(reply["menu"]) == [
        "single.writer",
        "single.reviewer",
        "gapcheck.reviewer",
        "flow.writer",
        "flow.reviewer",
        "multi.runs_as",
        "panel.members",
    ]
    assert reply["menu"]["panel.members"] == {
        "value": ["codex:gpt-5", "opencode:vendor/model:free"],
        "state": "set",
        "members": [
            {
                "value": "codex:gpt-5",
                "state": "set",
                "engine": "codex",
                "model": "gpt-5",
                "effort": "high",
                "reason": None,
            },
            {
                "value": "opencode:vendor/model:free",
                "state": "set",
                "engine": "opencode",
                "model": "vendor/model:free",
                "effort": None,
                "reason": None,
            },
        ],
    }
    assert choices.allowed_values(reply["answers"])["panel.members"] == {
        "values": ["claude:opus", "codex:gpt-5", "opencode:vendor/model:free"]
    }
    assert choices.parse_value(
        "panel.members", "opencode:vendor/model:free,codex:gpt-6-astra"
    ) == ["opencode:vendor/model:free", "codex:gpt-6-astra"]
    assert choices.parse_value("panel.members", "") == []
    choices.set_settings({"panel.members": []}, env=panel_env)
    assert choices.read(env=panel_env)["menu"]["panel.members"] == {
        "value": [],
        "state": "empty",
        "members": [],
    }


@pytest.mark.parametrize(
    ("value", "enabled", "connected", "shortlist", "state", "reason"),
    [
        ("bad", "off", False, [], "invalid", "not <engine>:<model>"),
        ("ask", "on", True, [], "invalid", "not <engine>:<model>"),
        ("codex:gpt-5", "off", False, [], "engine off", "codex is off"),
        ("codex:gpt-5", "on", False, [], "not connected", "codex is not connected"),
        (
            "codex:gpt-5",
            "on",
            True,
            [],
            "not shortlisted",
            "not on the codex shortlist",
        ),
        ("codex:gpt-5", "on", True, ["gpt-5@low"], "set", None),
    ],
)
def test_panel_member_row_check_order(
    panel_env: dict[str, str],
    value: str,
    enabled: str,
    connected: bool,
    shortlist: list[str],
    state: str,
    reason: str | None,
) -> None:
    answers = choices.read(env=panel_env)["answers"]
    answers["panel.members"]["value"] = [value]
    answers["engine.codex"]["value"] = enabled
    answers["shortlist.codex"]["value"] = shortlist
    result = choices.panel_row(answers, {"codex": connected})
    assert result["state"] == "set"
    row = result["members"][0]
    assert row["state"] == state
    assert row["reason"] == reason
    assert row["effort"] == ("low" if state == "set" else None)
    assert "run_as" not in row
    assert row["engine"] == (None if state == "invalid" else "codex")
    assert row["model"] == (None if state == "invalid" else "gpt-5")


def test_panel_members_accepts_eight_and_empty_layers(
    panel_env: dict[str, str],
) -> None:
    values = [f"codex:model-{n}" for n in range(8)]
    choices.set_settings(
        {
            "shortlist.codex": [f"model-{n}@low" for n in range(8)],
            "panel.members": values,
        },
        env=panel_env,
    )
    assert choices.read(env=panel_env)["menu"]["panel.members"]["value"] == values
    choices.set_once({"panel.members": []}, env=panel_env)
    choices.claim("panel-choice", env=panel_env)
    reply = choices.read("panel-choice", env=panel_env)
    assert _answer(reply, "panel.members") == ([], "one-time")
    assert reply["menu"]["panel.members"]["state"] == "empty"
    reply = choices.read(
        "panel-choice", request={"panel.members": values}, env=panel_env
    )
    assert _answer(reply, "panel.members") == (values, "request")


@pytest.mark.parametrize("layer", ["setting", "one-time", "claim"])
def test_broken_panel_data_preserves_other_settings(
    panel_env: dict[str, str], layer: str
) -> None:
    choices.set_settings(
        {"engine.codex": "off", "sandbox.codex": "on", "worker.network": "on"},
        env=panel_env,
    )
    claim = None
    if layer == "setting":
        _raw(panel_env, "INSERT INTO settings VALUES (?, ?)", "panel.members", "{")
    elif layer == "one-time":
        choices.set_once({"panel.members": []}, env=panel_env)
        _raw(
            panel_env,
            "UPDATE once SET value = ?",
            json.dumps({"panel.members": "bad", "multi.runs_as": "flow"}),
        )
    else:
        choices.set_once({"panel.members": [], "multi.runs_as": "flow"}, env=panel_env)
        choices.claim("panel-choice", env=panel_env)
        _raw(
            panel_env,
            "UPDATE claims SET copy = ? WHERE id = ?",
            json.dumps({"panel.members": "bad", "multi.runs_as": "flow"}),
            "panel-choice",
        )
        claim = "panel-choice"
    reply = choices.read(claim, env=panel_env)
    assert reply["source_error"] is True
    assert reply["menu"] is None
    assert "panel.members" in reply["errors"][0]
    assert _answer(reply, "engine.codex") == ("off", "setting")
    assert _answer(reply, "sandbox.codex") == ("on", "setting")
    assert _answer(reply, "worker.network") == ("on", "setting")
    if layer == "claim":
        assert _answer(reply, "multi.runs_as") == ("flow", "one-time")


def test_panel_error_does_not_hide_other_corruption(panel_env: dict[str, str]) -> None:
    choices.set_settings({"panel.members": [], "app.theme": "dark"}, env=panel_env)
    _raw(
        panel_env,
        "UPDATE settings SET value = ? WHERE key IN (?, ?)",
        '"bad"',
        "panel.members",
        "app.theme",
    )
    reply = choices.read(env=panel_env)
    assert reply["source_error"]
    assert len(reply["errors"]) == 2
    assert all(answer["layer"] == "default" for answer in reply["answers"].values())


def test_invalid_panel_once_is_not_claimed(panel_env: dict[str, str]) -> None:
    choices.set_once({"panel.members": []}, env=panel_env)
    _raw(panel_env, "UPDATE once SET value = ?", '{"panel.members":"bad"}')
    reply = choices.claim("panel-choice", env=panel_env)
    assert reply["claim"]["status"] == "unknown"
    assert reply["source_error"]
    with sqlite3.connect(_db_path(panel_env)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM once").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0] == 0


def test_derived_rows_follow_their_single_row_while_same(env: dict[str, str]) -> None:
    choices.set_settings(
        {
            "shortlist.codex": ["gpt-5@high"],
            "shortlist.claude": ["opus@medium"],
            "single.reviewer": "codex:gpt-5",
            "single.writer_as": "subagent",
            "flow.writer": "claude:opus",
        },
        env=env,
    )
    menu = choices.read(env=env)["menu"]
    assert menu["gapcheck.reviewer"] == {**menu["single.reviewer"], "same": True}
    assert menu["flow.reviewer"]["same"] is True
    writer = menu["flow.writer"]
    assert writer["same"] is False
    assert (writer["engine"], writer["model"], writer["effort"]) == (
        "claude",
        "opus",
        "medium",
    )
    assert writer["run_as"] == "subagent"


def test_derived_rows_refuse_ask(env: dict[str, str]) -> None:
    with pytest.raises(choices.InvalidChoiceError):
        choices.set_settings({"flow.writer": "ask"}, env=env)


def test_derived_rows_refuse_a_model_off_the_shortlist(env: dict[str, str]) -> None:
    choices.set_settings({"shortlist.codex": ["gpt-5@high"]}, env=env)
    with pytest.raises(choices.InvalidChoiceError):
        choices.set_settings({"flow.writer": "codex:typo"}, env=env)
    choices.set_settings({"flow.writer": "codex:gpt-5"}, env=env)
    choices.set_settings({"flow.writer": "same"}, env=env)


@pytest.mark.parametrize("value", ["0", "10"])
def test_capacity_retries_bounds(env: dict[str, str], value: str) -> None:
    key = "provider.capacity_retries"
    choices.set_settings({key: value}, env=env)
    assert choices.read(env=env)["answers"][key]["value"] == value


@pytest.mark.parametrize("value", ["-1", "11", "", 0])
def test_invalid_capacity_retries(env: dict[str, str], value: object) -> None:
    with pytest.raises(choices.InvalidChoiceError):
        choices.set_settings({"provider.capacity_retries": value}, env=env)


@pytest.mark.parametrize("value", ["5", "15", "30", "60", "120", "300", "600"])
def test_capacity_wait_presets(env: dict[str, str], value: str) -> None:
    key = "provider.capacity_wait"
    choices.set_settings({key: value}, env=env)
    assert _answer(choices.read(env=env), key) == (value, choices.SETTING)


@pytest.mark.parametrize("value", ["4", "6", "45", "601", "30.5", True, 30])
def test_invalid_capacity_wait(env: dict[str, str], value: object) -> None:
    with pytest.raises(choices.InvalidChoiceError) as error:
        choices.set_settings({"provider.capacity_wait": value}, env=env)
    assert error.value.exit_code == 64
    assert "5, 15, 30, 60, 120, 300, 600" in str(error.value)


def _legacy_capacity_wait(env: dict[str, str], value: object) -> None:
    with db.open_write(env) as conn, db.transaction(conn):
        db.ensure_schema(conn)
        conn.execute(
            "INSERT INTO settings VALUES ('provider.capacity_wait', ?)",
            (json.dumps(value),),
        )


def _wait_storage(env: dict[str, str]) -> tuple[str, str | None, int]:
    with sqlite3.connect(_db_path(env)) as conn:
        (value,) = conn.execute(
            "SELECT value FROM settings WHERE key = 'provider.capacity_wait'"
        ).fetchone()
        meta = dict(conn.execute("SELECT key, value FROM meta"))
    return value, meta.get(choices.CAPACITY_WAIT_PRESETS), int(meta["generation"])


@pytest.mark.parametrize(
    ("old", "preset"),
    [
        ("10", "15"),
        ("45", "60"),
        ("90", "120"),
        ("210", "300"),
        ("450", "600"),
        ("44", "30"),
        ("23", "30"),
    ],
)
def test_legacy_capacity_wait_reads_then_migrates_once(
    env: dict[str, str], old: str, preset: str
) -> None:
    key = "provider.capacity_wait"
    _legacy_capacity_wait(env, old)
    assert _answer(choices.read(env=env), key) == (preset, choices.SETTING)
    assert choices.snapshot(env=env)["settings"][key] == preset
    assert _wait_storage(env) == (json.dumps(old), None, 0)
    reply = choices.set_settings({}, expect_generation=0, env=env)
    assert reply["settings"][key] == preset
    assert reply["generation"] == 1
    assert _wait_storage(env) == (json.dumps(preset), "1", 1)
    assert choices.set_settings({}, env=env)["generation"] == 1
    assert _wait_storage(env) == (json.dumps(preset), "1", 1)


def test_older_app_saves_a_legacy_wait_after_migration(env: dict[str, str]) -> None:
    key = "provider.capacity_wait"
    _legacy_capacity_wait(env, "90")
    choices.set_settings({"app.theme": "dark"}, env=env)
    assert _wait_storage(env) == ('"120"', "1", 1)

    with db.open_write(env) as conn, db.transaction(conn):
        conn.execute("UPDATE settings SET value = ? WHERE key = ?", ('"45"', key))
        db.bump_generation(conn)

    reply = choices.read(env=env)
    assert reply["errors"] == []
    assert _answer(reply, key) == ("60", choices.SETTING)
    assert _answer(reply, "app.theme") == ("dark", choices.SETTING)
    assert _wait_storage(env) == ('"45"', "1", 2)

    choices.set_settings({"worker.network": "on"}, expect_generation=2, env=env)
    assert _wait_storage(env) == ('"60"', "1", 3)
    assert choices.set_settings({}, env=env)["generation"] == 3


def test_stored_capacity_wait_preset_needs_no_migration(env: dict[str, str]) -> None:
    _legacy_capacity_wait(env, "120")
    before = _wait_storage(env)
    assert _answer(choices.read(env=env), "provider.capacity_wait") == (
        "120",
        "setting",
    )
    choices.set_settings({}, env=env)
    assert _wait_storage(env) == before


def test_capacity_wait_and_model_id_migrations_share_a_generation(
    env: dict[str, str],
) -> None:
    _legacy_capacity_wait(env, "45")
    _raw(env, "DELETE FROM meta WHERE key = ?", choices.OPENCODE_ID_FORMAT)
    _raw(env, "INSERT INTO settings VALUES ('shortlist.opencode', ?)", '["qwen/test"]')
    reply = choices.set_settings({}, env=env)
    assert reply["settings"]["shortlist.opencode"] == ["openrouter/qwen/test"]
    assert _wait_storage(env) == ('"60"', "1", 1)


@pytest.mark.parametrize("value", ["4", "601", "30.5", "030", "+45", 45, True])
def test_invalid_stored_wait_stays_invalid(env: dict[str, str], value: object) -> None:
    _legacy_capacity_wait(env, value)
    before = _wait_storage(env)
    reply = choices.read(env=env)
    assert reply["source_error"]
    assert "provider.capacity_wait" in reply["errors"][0]
    choices.set_settings({}, env=env)
    assert _wait_storage(env) == before


@pytest.mark.parametrize("folder", ["config", "state"])
def test_sandbox_read_refuses_ember_private_folder_and_alias(
    env: dict[str, str], tmp_path: Path, folder: str
) -> None:
    private = paths.config_dir(env) if folder == "config" else paths.state_dir(env)
    private.mkdir(parents=True, exist_ok=True)
    alias = tmp_path / "alias"
    alias.symlink_to(private, target_is_directory=True)
    for path in (private, private / "child", alias / "child"):
        with pytest.raises(
            choices.InvalidChoiceError, match="Ember's configuration or state"
        ):
            choices.set_settings({"sandbox.read": [str(path)]}, env=env)
    secret = str(Path(env["HOME"]) / ".ssh")
    choices.set_settings({"sandbox.read": [secret]}, env=env)
    assert choices.read(env=env)["answers"]["sandbox.read"]["value"] == [secret]


def test_sandbox_read_json_lists_preserve_commas_and_quotes(
    env: dict[str, str],
) -> None:
    folders = [
        str(Path(env["HOME"]) / 'tool, "version"'),
        str(Path(env["HOME"]) / "cache"),
    ]
    value = choices.parse_value("sandbox.read", json.dumps(folders))
    choices.set_settings({"sandbox.read": value}, env=env)
    assert choices.read(env=env)["answers"]["sandbox.read"]["value"] == folders
    assert choices.parse_value("sandbox.read", "/a,/b") == ["/a", "/b"]
    for invalid in ("[", "[1]", '["/a", null]'):
        with pytest.raises(choices.InvalidChoiceError):
            choices.parse_value("sandbox.read", invalid)


@pytest.mark.parametrize(
    "legacy_model", ["anthropic/claude-x", "openrouter/anthropic/claude-x"]
)
def test_legacy_opencode_settings_all_layers_migrate_atomically(
    env: dict[str, str], legacy_model: str
) -> None:
    selection = f"opencode:{legacy_model}"
    values = {
        "shortlist.opencode": [legacy_model + "@high"],
        "single.writer": selection,
        "single.reviewer": selection,
        "flow.writer": selection,
        "flow.reviewer": selection,
        "gapcheck.reviewer": selection,
        "panel.members": [selection],
    }
    choices.set_settings(values, env=env, now=T0)
    once = {"single.writer": selection, "panel.members": [selection]}
    choices.set_once(once, env=env, now=T0)
    choices.claim("old-claim", env=env, now=T0)
    choices.set_once(once, env=env, now=T0 + 1)
    _raw(env, "DELETE FROM meta WHERE key = ?", choices.OPENCODE_ID_FORMAT)
    before = _generation(env)
    expected = "openrouter/anthropic/claude-x"

    def stored() -> list[list[tuple[Any, ...]]]:
        with sqlite3.connect(_db_path(env)) as conn:
            return [
                list(conn.execute(f"SELECT * FROM {table}"))
                for table in ("meta", "settings", "once", "claims")
            ]

    original = stored()
    snap = choices.snapshot(env=env, now=T0 + 2)
    assert snap["settings"]["shortlist.opencode"] == [expected + "@high"]
    assert snap["settings"]["panel.members"] == ["opencode:" + expected]
    assert snap["once"]["values"]["single.writer"] == "opencode:" + expected
    assert snap["once"]["set_at"] == T0 + 1
    for row in (*choices.MENU_KEYS, *choices.DERIVED_KEYS):
        assert snap["menu"][row]["model"] == expected
        assert snap["menu"][row]["effort"] == "high"
    held = choices.read("old-claim", env=env, now=T0 + 2)
    assert held["menu"]["single.writer"]["model"] == expected
    assert held["answers"]["panel.members"]["value"] == ["opencode:" + expected]
    assert held["claim"]["status"] == "claimed"
    assert stored() == original
    with pytest.raises(db.StaleGenerationError):
        choices.set_settings(
            {"worker.network": "off"}, expect_generation=before - 1, env=env, now=T0 + 2
        )
    assert stored() == original
    changed = choices.set_settings(
        {"worker.network": "off"}, expect_generation=before, env=env, now=T0 + 2
    )
    assert changed["generation"] == before + 1
    assert choices.snapshot(env=env, now=T0 + 2)["once"] == snap["once"]
    assert choices.read("old-claim", env=env, now=T0 + 2)["menu"] == held["menu"]
    with sqlite3.connect(_db_path(env)) as conn:
        assert conn.execute(
            "SELECT value FROM meta WHERE key = ?", (choices.OPENCODE_ID_FORMAT,)
        ).fetchone() == ("1",)
        assert conn.execute(
            "SELECT at FROM claims WHERE id = 'old-claim'"
        ).fetchone() == (T0,)
    pending = choices.claim("new-claim", env=env, now=T0 + 3)
    assert pending["menu"]["single.writer"]["model"] == expected
    assert pending["answers"]["panel.members"]["value"] == ["opencode:" + expected]
    choices.set_settings(
        {
            "shortlist.opencode": ["anthropic/claude-x@max"],
            "single.writer": "opencode:anthropic/claude-x",
        },
        env=env,
        now=T0 + 4,
    )
    assert (
        choices.read(env=env, now=T0 + 5)["menu"]["single.writer"]["model"]
        == "anthropic/claude-x"
    )


def test_worktree_prepare_default_and_saved_json(
    env: dict[str, str], tmp_path: Path
) -> None:
    assert _answer(choices.read(env=env), "worktree.prepare") == ({}, "default")
    values = {str(tmp_path / 'repo, "one"'): "npm ci && npm test", "/other": ""}
    parsed = choices.parse_value("worktree.prepare", json.dumps(values))
    choices.set_settings({"worktree.prepare": parsed}, env=env)
    assert _answer(choices.read(env=env), "worktree.prepare") == (values, "setting")
    assert choices.snapshot(env=env)["settings"]["worktree.prepare"] == values
    choices.clear_settings(["worktree.prepare"], env=env)
    assert _answer(choices.read(env=env), "worktree.prepare") == ({}, "default")


@pytest.mark.parametrize(
    "value", [None, [], "npm ci", {"relative": "npm ci"}, {1: "npm ci"}, {"/repo": 1}]
)
def test_worktree_prepare_invalid(value: object) -> None:
    with pytest.raises(choices.InvalidChoiceError, match="worktree.prepare"):
        choices.validate_value("worktree.prepare", value)


@pytest.mark.parametrize(
    "text", ["", "{", "null", "[]", '{"/repo":null}', '{"/repo":"one","/repo":"two"}']
)
def test_worktree_prepare_invalid_json(text: str) -> None:
    with pytest.raises(choices.InvalidChoiceError, match="worktree.prepare"):
        choices.parse_value("worktree.prepare", text)


@pytest.mark.parametrize("layer", [choices.ONCE, choices.REQUEST])
def test_worktree_prepare_standing_only(env: dict[str, str], layer: str) -> None:
    with pytest.raises(choices.InvalidChoiceError, match="standing setting only"):
        choices.validate_value("worktree.prepare", {}, layer)
    with pytest.raises(choices.InvalidChoiceError, match="standing setting only"):
        if layer == choices.ONCE:
            choices.set_once({"worktree.prepare": {}}, env=env)
        else:
            choices.read(request={"worktree.prepare": {}}, env=env)


def test_worktree_prepare_rejects_resolved_duplicate(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(repo, target_is_directory=True)
    for other in (alias, repo / ".." / "repo"):
        with pytest.raises(choices.InvalidChoiceError, match="listed twice"):
            choices.validate_value(
                "worktree.prepare", {str(repo): "npm ci", str(other): ""}
            )


def test_worktree_prepare_cli_json(
    env: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ember.cli import main

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    value = {str(tmp_path / "repo"): "printf '%s' 'a,b=c'"}
    assert (
        main(["choices", "--set", "worktree.prepare=" + json.dumps(value)], env=env)
        == 0
    )
    assert _answer(choices.read(env=env), "worktree.prepare") == (value, "setting")


def test_brief_keeps_a_null_menu_and_the_error_fields() -> None:
    reply = {
        "answers": {
            "engine.codex": {"value": "on", "layer": "default"},
            "worker.network": {"value": "off", "layer": "default"},
        },
        "claim": {"id": "run-000001", "status": "unknown"},
        "generation": 3,
        "errors": ["single.writer: bad"],
        "source_error": True,
        "menu": None,
    }
    assert choices.brief(reply) == {
        **reply,
        "answers": {"engine.codex": {"value": "on", "layer": "default"}},
    }


def test_brief_keeps_the_layer_of_a_claimed_one_time_writer(
    env: dict[str, str],
) -> None:
    choices.set_once({"single.writer": "ask"}, env=env)
    reply = choices.brief(choices.claim("run-000001", env=env))
    assert reply["claim"]["status"] == "claimed"
    assert reply["answers"]["single.writer"] == {"value": "ask", "layer": "one-time"}
    assert reply["answers"]["single.reviewer"]["layer"] == "default"
    assert set(reply["answers"]) >= set(choices.BRIEF_ANSWER_KEYS)
    assert "worker.network" not in reply["answers"]


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("codex:gpt-5", "not a list of strings"),
        (["bad"], "not <engine>:<model>"),
        (["codex:gpt-5@low"], "not <engine>:<model>"),
        (["codex:gpt-5"] * 2, "listed more than once"),
        ([f"codex:model-{n}" for n in range(9)], "at most 8 fallback models"),
    ],
)
def test_fallback_list_invalid(value: object, message: str) -> None:
    with pytest.raises(choices.InvalidChoiceError, match=message):
        choices.validate_value("provider.fallback", value)


def test_fallback_list_is_a_standing_setting_of_shortlisted_models(
    panel_env: dict[str, str],
) -> None:
    assert choices.read(env=panel_env)["answers"]["provider.fallback"] == {
        "value": [],
        "layer": "default",
    }
    with pytest.raises(
        choices.InvalidChoiceError,
        match="provider.fallback: other is not on the codex shortlist",
    ):
        choices.set_settings({"provider.fallback": ["codex:other"]}, env=panel_env)
    with pytest.raises(choices.InvalidChoiceError):
        choices.set_once({"provider.fallback": ["codex:gpt-5"]}, env=panel_env)
    choices.set_settings({"provider.fallback": ["codex:gpt-5"]}, env=panel_env)
    assert choices.read(env=panel_env)["answers"]["provider.fallback"] == {
        "value": ["codex:gpt-5"],
        "layer": "setting",
    }


def test_fast_codex_uses_standing_shortlisted_model_names(env: dict[str, str]) -> None:
    assert choices.codex_speed(choices.read(env=env)["answers"], "gpt") == "standard"
    with pytest.raises(choices.InvalidChoiceError, match="one-time"):
        choices.set_once({"fast.codex": ["gpt"]}, env=env)
    choices.set_settings(
        {"fast.codex": ["gpt"], "shortlist.codex": ["gpt@high", "mini@low"]}, env=env
    )
    choices.set_settings({"shortlist.codex": ["mini@low"]}, env=env)
    with pytest.raises(choices.InvalidChoiceError, match="not on the codex shortlist"):
        choices.set_settings({"fast.codex": ["gpt", "other"]}, env=env)
    choices.set_settings({"fast.codex": ["gpt", "mini"]}, env=env)
    assert choices.codex_speed(choices.read(env=env)["answers"], "gpt") == "fast"
    choices.set_settings({"fast.codex": []}, env=env)
    assert choices.codex_speed(choices.read(env=env)["answers"], "mini") == "standard"


def _fallback_answers(
    entries: list[str], *, off: str | None = None
) -> dict[str, dict[str, Any]]:
    return {
        "provider.fallback": {"value": entries},
        "shortlist.codex": {"value": ["sol@max", "old@high", "mini@low"]},
        "shortlist.claude": {"value": ["opus@medium"]},
        "shortlist.opencode": {"value": ["vendor/flash@high"]},
        **{
            f"engine.{engine}": {"value": "off" if engine == off else "on"}
            for engine in ("codex", "claude", "opencode")
        },
    }


def test_fallback_worker_takes_the_first_usable_entry() -> None:
    answers = _fallback_answers(
        ["codex:sol", "codex:old", "codex:gone", "claude:opus", "opencode:vendor/flash"]
    )
    sol, old = ("codex", "sol"), ("codex", "old")
    opus, flash = ("claude", "opus"), ("opencode", "vendor/flash")
    second, third, last = (*old, "high"), (*opus, "medium"), (*flash, "high")

    def failed(kind: str, *workers: tuple[str, str]) -> list[tuple[str, str, str]]:
        return [(engine, model, kind) for engine, model in workers]

    def pick(
        failures: list[tuple[str, str, str]],
        **kwargs: Any,  # noqa: ANN401
    ) -> tuple[str, str, str] | None:
        row = choices.fallback_worker(answers, failures, **kwargs)
        return None if row is None else (row["engine"], row["model"], row["effort"])

    assert pick(failed("capacity", sol)) == second
    assert pick(failed("capacity", sol, old)) == third
    assert pick(failed("capacity", sol), avoid=[old]) == third
    assert pick(failed("outage", sol)) == third
    assert pick(failed("usage_limit", sol)) == third
    assert pick(failed("outage", sol, opus)) == last
    assert pick(failed("outage", sol), connected={"claude": False}) == last
    assert pick(failed("outage", opus, flash)) == ("codex", "sol", "max")
    assert pick(failed("capacity", sol, old, opus, flash)) is None
    # An engine is passed over for its own failure, not for a later one's kind.
    assert pick([(*sol, "outage"), (*opus, "capacity")]) == last
    assert pick([(*sol, "capacity"), (*opus, "outage")]) == second
    assert (
        choices.fallback_worker(_fallback_answers([]), failed("capacity", sol)) is None
    )
    without_claude = _fallback_answers(["claude:opus", "codex:old"], off="claude")
    row = choices.fallback_worker(without_claude, failed("capacity", sol))
    assert row is not None and (row["engine"], row["model"]) == ("codex", "old")


def test_a_fallback_entry_that_left_its_shortlist_can_be_removed(
    panel_env: dict[str, str],
) -> None:
    def save(entries: list[str]) -> None:
        choices.set_settings({"provider.fallback": entries}, env=panel_env)

    def saved() -> list[str]:
        return choices.read(env=panel_env)["answers"]["provider.fallback"]["value"]

    save(["codex:gpt-5", "claude:opus"])
    choices.set_settings({"shortlist.codex": ["other@high"]}, env=panel_env)
    assert saved() == ["codex:gpt-5", "claude:opus"]
    row = choices.fallback_rows(choices.read(env=panel_env)["answers"])[0]
    assert (row["model"], row["state"]) == ("gpt-5", "not shortlisted")
    # The stored entry stays through a reorder; a new entry is still checked.
    save(["claude:opus", "codex:gpt-5"])
    assert saved() == ["claude:opus", "codex:gpt-5"]
    with pytest.raises(
        choices.InvalidChoiceError,
        match="provider.fallback: gone is not on the codex shortlist",
    ):
        save(["claude:opus", "codex:gpt-5", "codex:gone"])
    save(["claude:opus"])
    with pytest.raises(choices.InvalidChoiceError, match="not on the codex shortlist"):
        save(["claude:opus", "codex:gpt-5"])
