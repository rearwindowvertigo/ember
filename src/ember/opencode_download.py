"""Owner-requested downloads of the OpenCode Desktop amd64 package."""

import hashlib
import http.client
import json
import os
import re
import secrets
import shutil
from collections.abc import Generator, Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from urllib.parse import urlsplit

from ember import deps, paths
from ember.engines import status
from ember.web import USER_AGENT

_RELEASES = "https://api.github.com/repos/anomalyco/opencode/releases?per_page=100"
_SOURCE = "https://github.com/anomalyco/opencode/releases/download"
_FILENAME = "opencode-desktop-linux-amd64.deb"
_MAX_SIZE = 512 * 1024 * 1024
_MAX_METADATA = 32 * 1024 * 1024


class StaleOffer(deps.ReadError):
    """The displayed or confirmed Desktop update is no longer current."""

    def __init__(self) -> None:
        """Direct the owner to refresh before confirming again."""
        super().__init__(
            "OpenCode Desktop changed. Use Check now and confirm a new download."
        )


@dataclass(frozen=True)
class Offer:
    """The installed version and the GitHub asset shown for confirmation."""

    installed: str
    version: str
    size: int
    sha256: str

    @property
    def url(self) -> str:
        """Return the exact upstream release URL for this package."""
        return f"{_SOURCE}/v{self.version}/{_FILENAME}"


def _check_cancel(cancel: Event) -> None:
    if cancel.is_set():
        raise deps.ReadError("Download cancelled.")


@contextmanager
def _get(url: str, cancel: Event) -> Generator[http.client.HTTPResponse]:
    """Follow only HTTPS asset redirects, checking each destination before use."""
    hosts = (
        {"api.github.com"}
        if url == _RELEASES
        else {"github.com", "release-assets.githubusercontent.com"}
    )
    for _ in range(5):
        _check_cancel(cancel)
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.netloc not in hosts or parts.fragment:
            raise deps.ReadError("Untrusted GitHub download redirect.")
        target = parts.path + ("?" + parts.query if parts.query else "")
        with closing(
            http.client.HTTPSConnection(parts.netloc, timeout=deps.TIMEOUT)
        ) as conn:
            conn.request(
                "GET",
                target,
                headers={"User-Agent": USER_AGENT, "Cache-Control": "no-cache"},
            )
            with conn.getresponse() as response:
                if response.status == 200:
                    yield response
                    return
                if response.status not in (301, 302, 303, 307, 308) or url == _RELEASES:
                    raise deps.ReadError(f"GitHub returned HTTP {response.status}.")
                url = response.getheader("Location") or ""
    raise deps.ReadError("Too many GitHub download redirects.")


def _chunks(
    response: http.client.HTTPResponse, limit: int, cancel: Event
) -> Iterator[bytes]:
    length = response.getheader("Content-Length")
    if length is not None and (not length.isdecimal() or not 0 < int(length) <= limit):
        raise deps.ReadError("Invalid GitHub response size.")
    total = 0
    while True:
        _check_cancel(cancel)
        chunk = response.read1(128 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise deps.ReadError("GitHub response exceeded the size limit.")
        yield chunk
    if not total or (length is not None and total != int(length)):
        raise deps.ReadError("Empty or incomplete GitHub response.")


def _release(releases: object, installed: str, newest: str) -> Offer:
    """Require the displayed version to identify the highest stable release."""
    if not isinstance(releases, list):
        raise deps.ReadError("Invalid GitHub release list.")
    matches = []
    for release in releases:
        if not isinstance(release, dict):
            raise deps.ReadError("Invalid GitHub release.")
        tag = release.get("tag_name")
        if (
            not isinstance(tag, str)
            or not tag.startswith("v")
            or not deps.DESKTOP_VERSION.fullmatch(tag[1:])
        ):
            continue
        if release.get("draft") is True or release.get("prerelease") is True:
            continue
        if release.get("draft") is not False or release.get("prerelease") is not False:
            raise deps.ReadError("Missing or invalid GitHub release flags.")
        if deps.dotted(tag[1:]) > deps.dotted(newest):
            raise StaleOffer()
        if tag == f"v{newest}":
            matches.append(release)
    if len(matches) != 1:
        raise StaleOffer()
    assets = matches[0].get("assets")
    if not isinstance(assets, list) or not all(isinstance(a, dict) for a in assets):
        raise deps.ReadError("Invalid GitHub asset list.")
    packages = [a for a in assets if a.get("name") == _FILENAME]
    if len(packages) != 1:
        raise deps.ReadError(f"Expected one {_FILENAME} in the GitHub release.")
    asset = packages[0]
    size, digest = asset.get("size"), asset.get("digest")
    if type(size) is not int or not 0 < size <= _MAX_SIZE:
        raise deps.ReadError("Invalid GitHub package size.")
    if not isinstance(digest, str) or not re.fullmatch(
        r"sha256:[0-9a-fA-F]{64}", digest
    ):
        raise deps.ReadError("Missing or invalid GitHub SHA-256 digest.")
    offer = Offer(installed, newest, size, digest[7:].lower())
    if (
        asset.get("state") != "uploaded"
        or asset.get("browser_download_url") != offer.url
    ):
        raise deps.ReadError("Invalid GitHub package state or download URL.")
    return offer


def _github(installed: str, newest: str, cancel: Event) -> Offer:
    with _get(_RELEASES, cancel) as response:
        data = b"".join(_chunks(response, _MAX_METADATA, cancel))
    try:
        releases = json.loads(data)
    except ValueError:
        raise deps.ReadError("GitHub returned invalid release JSON.") from None
    return _release(releases, installed, newest)


def _package_env(env: Mapping[str, str]) -> Mapping[str, str]:
    """Also look beside the system Desktop launcher for Debian package tools."""
    desktop, _ = status.opencode_paths()
    search = env.get("PATH", "")
    return {**env, "PATH": os.pathsep.join(filter(None, (search, str(desktop.parent))))}


def prepare(item: deps.Component, env: Mapping[str, str], cancel: Event) -> Offer:
    """Check the displayed update against GitHub and the installed bundle."""
    _check_cancel(cancel)
    newest = item.newest
    if (
        not item.download_available
        or item.status != deps.UPDATE_AVAILABLE
        or not item.installed
        or not newest
        or not deps.DESKTOP_VERSION.fullmatch(newest)
    ):
        raise StaleOffer()
    installed = deps.desktop_version(env)
    if installed != item.installed:
        raise StaleOffer()
    _check_cancel(cancel)
    env = _package_env(env)
    deps.validate_debian_version(installed, env)
    deps.validate_debian_version(newest, env)
    if not deps.debian_older(installed, newest, env):
        raise StaleOffer()
    return _github(installed, newest, cancel)


def _inspect(path: Path, version: str, env: Mapping[str, str]) -> None:
    env = _package_env(env)
    binary = shutil.which("dpkg-deb", path=env["PATH"])
    if not binary:
        raise deps.ReadError("dpkg-deb is not on PATH.")
    code, out, _ = deps.run_command(
        [binary, "--field", str(path), "Package", "Version", "Architecture"], env
    )
    expected = ["Architecture: amd64", "Package: opencode", f"Version: {version}"]
    if code or sorted(out.splitlines()) != expected:
        raise deps.ReadError(f"Expected the opencode {version} amd64 package.")


def download(
    item: deps.Component, offer: Offer, env: Mapping[str, str], cancel: Event
) -> Path:
    """Recheck the confirmation, stream and inspect the package, then publish."""
    if prepare(item, env, cancel) != offer:
        raise StaleOffer()
    root = paths.cache_dir(env)
    destination = root / "opencode-desktop" / f"{offer.version}-{secrets.token_hex(8)}"
    with paths.create_record_dir(destination, root=root) as staging:
        package = staging / _FILENAME
        digest = hashlib.sha256()
        size = 0
        with (
            os.fdopen(
                paths.open_private_file(package, os.O_WRONLY | os.O_EXCL), "wb"
            ) as stream,
            _get(offer.url, cancel) as response,
        ):
            for chunk in _chunks(response, offer.size, cancel):
                stream.write(chunk)
                digest.update(chunk)
                size += len(chunk)
            stream.flush()
            written = os.fstat(stream.fileno())
        if size != offer.size:
            raise deps.ReadError("Downloaded size differs from GitHub metadata.")
        if digest.hexdigest() != offer.sha256:
            raise deps.ReadError("Downloaded SHA-256 differs from GitHub metadata.")
        _check_cancel(cancel)
        if not os.path.samestat(written, package.lstat()):
            raise deps.ReadError("The staged package was replaced.")
        _inspect(package, offer.version, env)
        if _github(offer.installed, offer.version, cancel) != offer:
            raise StaleOffer()
        _check_cancel(cancel)
        if deps.desktop_version(env) != offer.installed:
            raise StaleOffer()
        current = package.lstat()
        if (
            not os.path.samestat(written, current)
            or current.st_ctime_ns != written.st_ctime_ns
        ):
            raise deps.ReadError("The staged package changed during verification.")
        # Leaving the staging context publishes the file atomically.
        _check_cancel(cancel)
    return destination / _FILENAME
