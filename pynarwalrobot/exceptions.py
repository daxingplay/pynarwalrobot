"""Exceptions raised by pynarwalrobot."""

from __future__ import annotations


class NarwalError(Exception):
    """Base error for Narwal API operations."""


class NarwalAuthError(NarwalError):
    """Authentication or token error."""


class NarwalConnectionError(NarwalError):
    """Network or WebSocket connectivity error."""


class NarwalCommandError(NarwalError):
    """Robot command returned an error or timed out."""
