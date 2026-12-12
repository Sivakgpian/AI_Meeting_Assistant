"""ULID identifiers: sortable, URL-safe, 26 characters."""

from __future__ import annotations

from ulid import ULID

ID_LENGTH = 26


def new_id() -> str:
    return str(ULID())


def is_valid_id(value: str) -> bool:
    if len(value) != ID_LENGTH:
        return False
    try:
        ULID.from_str(value)
    except ValueError:
        return False
    return True
