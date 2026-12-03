"""Exceptions of the git layer."""

from __future__ import annotations


class GitPrismError(Exception):
    """Base error. `message` is safe to show to the user."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class GitNotFoundError(GitPrismError):
    """`git` binary not found."""


class GitVersionError(GitPrismError):
    """Installed git is older than the required minimum."""


class NotARepositoryError(GitPrismError):
    """Directory is not inside a git repository."""


class BareRepositoryError(GitPrismError):
    """Bare repositories are not supported."""


class GitCommandError(GitPrismError):
    """git exited with an unexpected status code."""

    def __init__(self, message: str, returncode: int | None = None) -> None:
        super().__init__(message)
        self.returncode = returncode


class GitTimeoutError(GitCommandError):
    """The command exceeded its time limit and was killed."""


class InvalidBranchNameError(GitPrismError):
    """Invalid branch name."""


class BranchExistsError(GitPrismError):
    """The branch already exists."""


class NoRemoteError(GitPrismError):
    """No remote configured."""


class NoUpstreamError(GitPrismError):
    """The branch has no upstream."""


class DetachedHeadError(GitPrismError):
    """Operation unavailable with a detached HEAD."""


class InvalidSearchError(GitPrismError):
    """Search text is invalid for the selected field."""


class AmbiguousHashError(GitPrismError):
    """Hash prefix matches more than one commit."""


class DiscardNotAllowedError(GitPrismError):
    """Discarding changes is not allowed for this file."""
