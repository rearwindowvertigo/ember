import hashlib
import io
import json
import stat
from dataclasses import replace
from pathlib import Path
from threading import Event
from typing import Any

import pytest

from ember import deps, paths
from ember import opencode_download as desktop
from ember.engines import status
from ember.web import USER_AGENT

BODY = b"fake deb"
FILENAME = "opencode-desktop-linux-amd64.deb"
URL = f"https://github.com/anomalyco/opencode/releases/download/v2.6.4/{FILENAME}"
HASH = hashlib.sha256(BODY).hexdigest()
ITEM = deps.Component(
    "opencode-desktop",
    "OpenCode Desktop + CLI",
    "apps",
    deps.UPDATE_AVAILABLE,
    "2.6.3",
    "2.6.4",
    None,
    None,
    None,
    None,
    download_available=True,
)
OFFER = desktop.Offer("2.6.3", "2.6.4", len(BODY), HASH)


def _release(**changes: object) -> dict[str, Any]:
    return {
        "tag_name": "v2.6.4",
        "draft": False,
        "prerelease": False,
        "assets": [
            {
                "name": FILENAME,
                "browser_download_url": URL,
                "state": "uploaded",
                "size": len(BODY),
                "digest": f"sha256:{HASH}",
                **changes,
            }
        ],
    }


class Response(io.BytesIO):
    def __init__(self, body: bytes = b"", status: int = 200, **headers: str) -> None:
        super().__init__(body)
        self.status = status
        self.getheader = headers.get

    def read1(self, size: int | None = -1) -> bytes:
        assert size is not None and 0 < size <= 128 * 1024
        return self.read(min(size, 17))


def _metadata(**changes: object) -> Response:
    return Response(json.dumps([_release(**changes)]).encode())


@pytest.fixture
def replies(monkeypatch: pytest.MonkeyPatch) -> list[Response]:
    responses: list[Response] = []

    class Connection:
        def __init__(self, host: str, timeout: int) -> None:
            assert timeout == deps.TIMEOUT
            assert host in {
                "api.github.com",
                "github.com",
                "release-assets.githubusercontent.com",
            }
            self.host = host

        def request(self, method: str, target: str, headers: dict[str, str]) -> None:
            assert method == "GET" and headers["User-Agent"] == USER_AGENT
            assert f"https://{self.host}{target}" in {
                "https://api.github.com/repos/anomalyco/opencode/releases?per_page=100",
                URL,
                "https://release-assets.githubusercontent.com/file?token=1",
            }

        def getresponse(self) -> Response:
            return responses.pop(0)

        def close(self) -> None:
            pass

    monkeypatch.setattr(desktop.http.client, "HTTPSConnection", Connection)
    return responses


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    monkeypatch.setattr(deps, "desktop_version", lambda env: env["INSTALLED"])
    monkeypatch.setattr(status, "_OPENCODE_DESKTOP", str(tmp_path / "system/opencode"))
    for name, body in {
        "dpkg": """
case "$1" in
--validate-version) exit 0;;
--compare-versions) [ "$2 $3 $4" = '2.6.3 lt 2.6.4' ];;
*) exit 2;;
esac""",
        "dpkg-deb": """
[ "$1" = --field ] && [ -s "$2" ] || exit 2
[ "$3 $4 $5" = "Package Version Architecture" ] || exit 2
echo checked > "$XDG_CACHE_HOME/inspected"
echo "Package: ${PACKAGE:-opencode}"
echo "Version: ${VERSION:-2.6.4}"
echo "Architecture: ${ARCH:-amd64}"
exit "${EXIT:-0}" """,
    }.items():
        tool = tmp_path / name
        tool.write_text("#!/bin/sh\n" + body)
        tool.chmod(0o755)
    return {
        "PATH": str(tmp_path),
        "XDG_CACHE_HOME": str(tmp_path),
        "INSTALLED": "2.6.3",
    }


def _folder(env: dict[str, str]) -> Path:
    return paths.cache_dir(env) / "opencode-desktop"


@pytest.mark.parametrize("restricted", ["", "other"])
def test_package_tools_outside_path(
    env: dict[str, str], tmp_path: Path, replies: list[Response], restricted: str
) -> None:
    system = tmp_path / "system"
    system.mkdir()
    for tool in ("dpkg", "dpkg-deb"):
        (tmp_path / tool).rename(system / tool)
    env["PATH"] = str(tmp_path / restricted) if restricted else ""
    original = env.copy()
    replies.extend([_metadata(), _metadata(), Response(BODY), _metadata()])
    offer = desktop.prepare(ITEM, env, Event())
    path = desktop.download(ITEM, offer, env, Event()).path
    assert path.read_bytes() == BODY
    assert (tmp_path / "inspected").exists() and env == original


def test_new_release_invalidates_offer(
    env: dict[str, str], replies: list[Response]
) -> None:
    releases = [_release(), dict(_release(), tag_name="v2.6.5")]
    replies.append(Response(json.dumps(releases).encode()))
    with pytest.raises(desktop.StaleOffer):
        desktop.prepare(ITEM, env, Event())
    assert not _folder(env).exists()


def test_confirm_then_verify_and_publish(
    env: dict[str, str], replies: list[Response]
) -> None:
    releases = [
        dict(_release(), tag_name="v2.10.0", draft=True),
        dict(_release(), tag_name="v2.8.1", prerelease=True),
        _release(),
        dict(_release(), tag_name="v2.5.0"),
    ]
    replies.append(Response(json.dumps(releases).encode()))
    offer = desktop.prepare(ITEM, env, Event())
    assert offer == OFFER and offer.url == URL and not _folder(env).exists()
    replies.extend(
        [
            _metadata(),
            Response(
                status=302,
                Location="https://release-assets.githubusercontent.com/file?token=1",
            ),
            Response(BODY, **{"Content-Length": str(len(BODY))}),
            _metadata(),
        ]
    )
    path = desktop.download(ITEM, offer, env, Event()).path
    assert not replies and path.read_bytes() == BODY
    assert path.name == FILENAME and path.parent.parent == _folder(env)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert list(_folder(env).iterdir()) == [path.parent]


@pytest.mark.parametrize(
    "release",
    [
        [],
        {},
        [None],
        [_release(), _release()],
        [dict(_release(), assets=_release()["assets"] * 2)],
        [dict(_release(), assets=[])],
        [dict(_release(), tag_name="2.6.4")],
        [dict(_release(), tag_name="v2.06.4")],
        [dict(_release(), draft=0)],
        [dict(_release(), prerelease=None)],
        [dict(_release(), prerelease=True)],
        [_release(), dict(_release(), tag_name="v2.10.0")],
        [_release(name=FILENAME + ".bak")],
        [_release(state="open")],
        [_release(digest=None)],
        [_release(digest="sha256:" + "0" * 63)],
        [_release(digest="sha256:" + "x" * 64)],
        [_release(digest=HASH)],
        [_release(size=0)],
        [_release(size=True)],
        [_release(size=1.0)],
        [_release(size=-1)],
        [_release(size=2**31)],
        [_release(browser_download_url=URL + "?other")],
        [_release(browser_download_url=URL.replace("v2.6.4", "v2.6.5"))],
        [
            _release(
                browser_download_url=URL.replace("github.com", "github.com.example")
            )
        ],
    ],
)
def test_invalid_metadata(release: object) -> None:
    with pytest.raises(deps.ReadError):
        desktop._release(release, "2.6.3", "2.6.4")


@pytest.mark.parametrize("version", ["", None, "2.6.3", "2.6.2", "../../file"])
def test_no_downgrade_or_cache_url(
    env: dict[str, str], replies: list[Response], version: str | None
) -> None:
    with pytest.raises(desktop.StaleOffer, match="Check now"):
        desktop.prepare(replace(ITEM, newest=version), env, Event())


@pytest.mark.parametrize(
    "redirect",
    [
        "http://github.com/file",
        "https://github.com:443/file",
        "https://github.com@evil.test/file",
        "https://release-assets.githubusercontent.com.evil.test/file",
        "file:///tmp/file",
        "//github.com/file",
    ],
)
def test_redirect_refused(
    env: dict[str, str], replies: list[Response], redirect: str
) -> None:
    replies.extend([_metadata(), Response(status=302, Location=redirect)])
    with pytest.raises(deps.ReadError, match="redirect"):
        desktop.download(ITEM, OFFER, env, Event())
    assert not list(_folder(env).iterdir())


@pytest.mark.parametrize(
    ("body", "error"),
    [
        (b"", "Empty"),
        (BODY[:-1], "size"),
        (BODY + b"!", "size"),
        (BODY.upper(), "SHA-256"),
    ],
)
def test_verify_before_inspection(
    env: dict[str, str], replies: list[Response], body: bytes, error: str
) -> None:
    replies.extend([_metadata(), Response(body)])
    with pytest.raises(deps.ReadError, match=error):
        desktop.download(ITEM, OFFER, env, Event())
    assert not (Path(env["PATH"]) / "inspected").exists()
    assert not list(_folder(env).iterdir())


@pytest.mark.parametrize(
    ("key", "value"),
    [("PACKAGE", "other"), ("VERSION", "2.6.4-1"), ("ARCH", "arm64"), ("EXIT", "1")],
)
def test_wrong_package(
    env: dict[str, str], replies: list[Response], key: str, value: str
) -> None:
    env[key] = value
    replies.extend([_metadata(), Response(BODY)])
    with pytest.raises(deps.ReadError, match="opencode 2.6.4 amd64"):
        desktop.download(ITEM, OFFER, env, Event())
    assert not list(_folder(env).iterdir())


@pytest.mark.parametrize("change", ["installed", "digest", "cancel", "disconnect"])
def test_change_during_transfer(
    env: dict[str, str], replies: list[Response], change: str
) -> None:
    cancel = Event()

    class Transfer(Response):
        def read1(self, size: int | None = -1) -> bytes:
            if self.tell():
                if change == "installed":
                    env["INSTALLED"] = "2.6.4"
                elif change == "cancel":
                    cancel.set()
                elif change == "disconnect":
                    raise TimeoutError("timed out")
            return super().read1(size)

    replies.extend(
        [
            _metadata(),
            Transfer(BODY),
            _metadata(digest="sha256:" + "a" * 64)
            if change == "digest"
            else _metadata(),
        ]
    )
    with pytest.raises(
        (deps.ReadError, TimeoutError), match="Check now|cancelled|timed out"
    ):
        desktop.download(ITEM, OFFER, env, cancel)
    assert not list(_folder(env).iterdir())


def test_stale_confirmation(env: dict[str, str], replies: list[Response]) -> None:
    replies.append(_metadata(size=161131556))
    with pytest.raises(desktop.StaleOffer, match="Check now"):
        desktop.download(ITEM, OFFER, env, Event())
    assert not _folder(env).exists()


def test_refuse_output_symlink(
    env: dict[str, str], replies: list[Response], tmp_path: Path
) -> None:
    other = tmp_path / "other"
    other.mkdir()
    _folder(env).parent.mkdir()
    _folder(env).symlink_to(other)
    replies.append(_metadata())
    with pytest.raises(NotADirectoryError):
        desktop.download(ITEM, OFFER, env, Event())
    assert not list(other.iterdir())


@pytest.mark.parametrize("change", ["installed", "replaced", "collision"])
def test_changes_during_final_check(
    env: dict[str, str],
    replies: list[Response],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    monkeypatch.setattr(desktop.secrets, "token_hex", lambda _: "unique")
    target = _folder(env) / "2.6.4-unique"
    other = tmp_path / "other"
    other.write_bytes(b"original")

    class Changed(Response):
        def read1(self, size: int | None = -1) -> bytes:
            if not self.tell():
                if change == "installed":
                    env["INSTALLED"] = "2.7.0"
                elif change == "collision":
                    target.symlink_to(other)
                else:
                    (staged,) = _folder(env).glob(f"*/{FILENAME}")
                    staged.unlink()
                    staged.symlink_to(other)
            return super().read1(size)

    replies.extend([_metadata(), Response(BODY), Changed(_metadata().getvalue())])
    with pytest.raises((deps.ReadError, FileExistsError)):
        desktop.download(ITEM, OFFER, env, Event())
    assert other.read_bytes() == b"original"
    assert list(_folder(env).iterdir()) == ([target] if change == "collision" else [])


@pytest.mark.parametrize("body", [b"", b"invalid json", b"{}"])
def test_bad_release_response(
    env: dict[str, str], replies: list[Response], body: bytes
) -> None:
    replies.append(Response(body))
    with pytest.raises(deps.ReadError):
        desktop.prepare(ITEM, env, Event())
    assert not _folder(env).exists()


@pytest.fixture
def saved(env: dict[str, str], replies: list[Response]) -> desktop.Verified:
    replies.extend([_metadata(), Response(BODY), _metadata()])
    return desktop.download(ITEM, OFFER, env, Event())


def test_snapshot_is_a_separate_private_copy(
    env: dict[str, str], replies: list[Response], saved: desktop.Verified
) -> None:
    replies.append(_metadata())
    package = desktop.snapshot(ITEM, saved, env, Event())
    assert package.path.read_bytes() == BODY
    assert not package.path.samefile(saved.path)
    assert stat.S_IMODE(package.path.stat().st_mode) == 0o600
    assert package.path.suffix == ".deb"
    desktop.recheck(package, env)
    env["INSTALLED"] = OFFER.version
    with pytest.raises(desktop.StaleOffer):
        desktop.recheck(package, env)
    assert saved.path.read_bytes() == BODY


@pytest.mark.parametrize(
    "change",
    [
        "replaced",
        "symlink",
        "folder",
        "link",
        "mode",
        "public",
        "digest",
        "size",
        "version",
        "package",
        "arch",
        "new_digest",
        "installed",
        "missing",
    ],
)
def test_refuse_changed_download(
    env: dict[str, str],
    replies: list[Response],
    saved: desktop.Verified,
    change: str,
) -> None:
    path = saved.path
    other = path.with_suffix(".original")
    metadata = _metadata()
    if change in ("replaced", "symlink"):
        path.rename(other)
        if change == "replaced":
            path.write_bytes(BODY)
            path.chmod(0o600)
        else:
            path.symlink_to(other)
    elif change == "folder":
        directory = path.parent.rename(path.parent.with_suffix(".original"))
        path.parent.symlink_to(directory)
    elif change == "link":
        other.hardlink_to(path)
    elif change == "mode":
        path.chmod(0o644)
    elif change == "public":
        path.parent.chmod(0o755)
    elif change in ("digest", "size"):
        path.write_bytes(b"x" * (len(BODY) + int(change == "size")))
        saved = replace(saved, written=path.stat())
    elif change == "new_digest":
        metadata = _metadata(digest="sha256:" + "f" * 64)
    elif change == "missing":
        path.unlink()
    else:
        env[change.upper()] = "2.7.0"
    replies.append(metadata)
    with pytest.raises((deps.ReadError, OSError)):
        desktop.snapshot(ITEM, saved, env, Event())
    assert not list(_folder(env).glob("install-*"))


@pytest.mark.parametrize("change", ["replaced", "edited", "symlink", "identity"])
def test_refuse_changed_snapshot(
    env: dict[str, str], replies: list[Response], saved: desktop.Verified, change: str
) -> None:
    replies.append(_metadata())
    package = desktop.snapshot(ITEM, saved, env, Event())
    if change == "identity":
        env["PACKAGE"] = "other"
    elif change == "edited":
        package.path.write_bytes(b"modified")
    else:
        package.path.unlink()
        if change == "symlink":
            package.path.symlink_to(saved.path)
        else:
            package.path.write_bytes(BODY)
            package.path.chmod(0o600)
    with pytest.raises(deps.ReadError):
        desktop.recheck(package, env)
    assert saved.path.read_bytes() == BODY
