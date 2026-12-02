"""Keep an empty, reusable Git source for question-only panels."""

import os
import stat
from pathlib import Path

from ember import paths
from ember.runs import exits
from ember.runs.core import Core, RunError


def _initialize(checkout: Path, core: Core) -> None:
    """Publish an empty checkout without using the owner's templates or hooks."""
    git = Core(
        {key: value for key, value in core.env.items() if not key.startswith("GIT_")}
        | {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    )
    with paths.worktree_lock(checkout / ".git", core.env):
        if os.path.lexists(checkout):
            return
        with paths.create_record_dir(checkout, root=checkout.parent) as temporary:
            commands = (
                ("init", "-q", "--template=", "-b", "main"),
                ("config", "--local", "core.hooksPath", os.devnull),
                (
                    "-c",
                    "user.name=Ember",
                    "-c",
                    "user.email=ember@localhost",
                    "commit",
                    "-q",
                    "--allow-empty",
                    "-m",
                    "Empty panel input",
                ),
            )
            for args in commands:
                result = git._git(temporary, *args)
                if result.returncode:
                    raise OSError(result.stderr.strip() or f"git {args[0]} failed")


def checkout(core: Core, *, initialize: bool) -> tuple[Path, str | None]:
    """Return the managed source path and its empty commit, if it exists."""
    data = paths.data_dir(core.env)
    location = data / "panel-input"
    if core._which("git") is None:
        raise RunError(exits.UNAVAILABLE, "git is not on PATH", "git")
    try:
        root = data.resolve(strict=data.is_symlink())
        location = root / location.name
        if root.exists():
            info = root.stat()
            if info.st_uid != os.getuid() or (
                data != root and stat.S_IMODE(info.st_mode) != paths.DIR_MODE
            ):
                raise OSError(f"{root} must be owned by this user and private")
        if initialize and not os.path.lexists(location):
            _initialize(location, core)
        if not os.path.lexists(location):
            return location, None
        info = location.lstat()
        dotgit = location / ".git"
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != paths.DIR_MODE
            or list(location.iterdir()) != [dotgit]
            or not stat.S_ISDIR(dotgit.lstat().st_mode)
        ):
            raise OSError(f"{location} is not a private empty checkout")
        top = core._git_out(location, "rev-parse", "--show-toplevel")
        common = core._git_out(
            location, "rev-parse", "--path-format=absolute", "--git-common-dir"
        )
        base = core._git_out(location, "rev-parse", "--verify", "HEAD^{commit}")
        if (
            top != str(location)
            or common != str(dotgit)
            or not base
            or core._git_out(location, "ls-tree", "--name-only", base) != ""
        ):
            raise OSError(f"{location} must have its own Git folder and an empty HEAD")
        return location, base
    except OSError as error:
        raise RunError(
            exits.UNAVAILABLE,
            f"cannot use the question-only checkout: {error}",
            "fix",
            fix=f"check the managed empty checkout at {location}",
        ) from error
