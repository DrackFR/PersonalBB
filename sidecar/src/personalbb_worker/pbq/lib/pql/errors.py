"""Typed errors raised by pql."""

from __future__ import annotations


class PQLError(Exception):
    """The worker answered with an error, or a request could not be completed.

    `status` is the HTTP status (None for transport problems), `path` the worker route, `payload` the decoded
    JSON error body when there was one."""

    def __init__(self, message: str, status: int | None = None, path: str | None = None, payload=None):
        super().__init__(message)
        self.status, self.path, self.payload = status, path, payload


class WorkerNotRunning(PQLError):
    """Nothing is listening at the worker address (PERSONALBB_URL)."""


class QueryError(PQLError, ValueError):
    """A query string or a Request is invalid. `pos` is the 0-based character offset of the problem in the query
    string (None when the error is not tied to a position)."""

    def __init__(self, message: str, pos: int | None = None, text: str | None = None):
        self.pos, self.text = pos, text
        if pos is not None and text is not None:
            line_start = text.rfind("\n", 0, pos) + 1
            line_end = text.find("\n", pos)
            line = text[line_start:line_end if line_end >= 0 else len(text)]
            message = f"{message} (position {pos})\n  {line}\n  {' ' * (pos - line_start)}^"
        super().__init__(message)


class PandasMissing(ImportError):
    """pandas is needed for DataFrames and calculations but is not installed in this Python."""
