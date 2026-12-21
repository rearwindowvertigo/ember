"""Install one confirmed OpenCode Desktop update through PackageKit."""

import os
from collections.abc import Callable
from contextlib import suppress
from functools import partial
from threading import Event

from ember import deps, opencode_download
from ember.app.context import AppContext
from ember.app.updater import PackageKitTransport, TransactionResult

_SIMULATE = 4
# PkInfoEnum. The apt backend can also mark a local file untrusted and finished.
_UPDATING = 11
_INSTALLING = 12
_FINISHED = 18
_UNTRUSTED = 23


def safe_plan(packages: tuple[tuple[int, str], ...], version: str) -> bool:
    """Require one local install or update and only annotations for that ID."""
    if not deps.DESKTOP_VERSION.fullmatch(version):
        return False
    action = False
    target = f"opencode;{version};amd64;local"
    for info, package_id in packages:
        if package_id != target:
            return False
        if info in (_INSTALLING, _UPDATING) and not action:
            action = True
        elif info not in (_UNTRUSTED, _FINISHED):
            return False
    return action


def _remove(package: opencode_download.Verified) -> None:
    with suppress(OSError):
        if os.path.samestat(package.path.lstat(), package.written):
            package.path.unlink()


class DesktopInstall:
    """Own one snapshot from preparation through the terminal transaction."""

    def __init__(
        self,
        context: AppContext,
        transport: PackageKitTransport,
        saved: opencode_download.Verified,
        progress: Callable[[str], None],
        finished: Callable[[str, bool], None],
    ) -> None:
        """Bind callbacks to a single confirmed download."""
        self._context = context
        self._transport = transport
        self._saved = saved
        self._progress = progress
        self._finished = finished
        self._cancel = Event()
        self._package: opencode_download.Verified | None = None
        self._phase = "ready"
        self._dispatched = False
        self._stopped = False

    def invalidate(self) -> None:
        """Block further dispatch without deleting a file in use by PackageKit."""
        self._cancel.set()

    def stop(self) -> None:
        """Prevent dispatch and new verification reads during shutdown."""
        self._stopped = True
        self.invalidate()

    def start(self, item: deps.Component) -> None:
        """Recheck the offer and make a private snapshot on the pool."""
        if self._phase != "ready":
            return
        self._phase = "preparing"
        self._progress("Checking OpenCode Desktop and the verified package…")
        self._context.tasks.run(
            partial(
                opencode_download.snapshot,
                item,
                self._saved,
                self._context.env,
                self._cancel,
            ),
            self._prepared,
            self._failed,
        )

    def _prepared(self, package: opencode_download.Verified) -> None:
        if self._phase != "preparing":
            return
        self._package = package
        if self._cancel.is_set():
            self._failed(opencode_download.StaleOffer())
            return
        self._progress("Checking the PackageKit installation plan…")
        self._transaction(package, _SIMULATE)

    def _transaction(self, package: opencode_download.Verified, flags: int) -> None:
        phase = self._phase = "simulating" if flags else "installing"

        def check(dispatch: Callable[[str | None], None]) -> None:
            def checked(_: None) -> None:
                if self._phase != phase or self._cancel.is_set():
                    dispatch(str(opencode_download.StaleOffer()))
                    return
                if not flags:
                    self._dispatched = True
                    self._progress("Installing OpenCode Desktop with PackageKit…")
                dispatch(None)

            if flags or self._cancel.is_set():
                checked(None)
            else:
                self._context.tasks.run(
                    partial(opencode_download.recheck, package, self._context.env),
                    checked,
                    lambda error: dispatch(str(error)),
                )

        def completed(result: TransactionResult) -> None:
            if self._phase != phase:
                return
            if self._stopped:
                self._end("")
            elif result.error is not None:
                self._failed(deps.ReadError(result.error))
            elif flags:
                if self._cancel.is_set():
                    self._failed(opencode_download.StaleOffer())
                elif not safe_plan(result.packages, package.offer.version):
                    self._failed(
                        deps.ReadError(
                            "PackageKit did not propose only the requested "
                            "opencode amd64 update."
                        )
                    )
                else:
                    self._progress("Rechecking the package and installed bundle…")
                    self._transaction(package, 0)
            elif self._dispatched:
                self._verify_install()
            else:
                self._failed(deps.ReadError("PackageKit did not start the update."))

        try:
            self._transport.transact(
                "InstallFiles",
                [flags, [str(package.path)]],
                completed,
                before_dispatch=check,
            )
        except (OSError, RuntimeError, AttributeError) as error:
            if self._phase == phase:
                self._failed(error)

    def _verify_install(self) -> None:
        self._phase = "verifying"
        version = self._saved.offer.version
        self._progress("Verifying the installed Desktop package and bundled CLI…")

        def verified(installed: str) -> None:
            if installed == version:
                self._end(
                    f"OpenCode Desktop + CLI {version} installed and verified. "
                    "Restart OpenCode Desktop to use the update."
                )
            else:
                mismatch(f"Found {installed}.")

        def mismatch(reason: str) -> None:
            self._end(
                f"PackageKit reported success, but Ember could not verify "
                f"OpenCode Desktop + CLI {version}. {reason} "
                "Check now and follow the Desktop repair guidance."
            )

        self._context.tasks.run(
            partial(deps.desktop_version, self._context.env),
            verified,
            lambda error: mismatch(str(error)),
        )

    def _failed(self, error: Exception) -> None:
        self._end(
            f"OpenCode Desktop installation failed. {error} "
            "Use Check now and download again before retrying."
        )

    def _end(self, message: str) -> None:
        if self._phase == "done":
            return
        self._phase = "done"
        if self._package is not None:
            self._context.tasks.run(
                partial(_remove, self._package), lambda _: None, lambda _: None
            )
        if not self._stopped:
            self._finished(message, self._dispatched)
