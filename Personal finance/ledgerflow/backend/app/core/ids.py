"""
ID parsing
==========
Every route takes resource IDs as plain strings. Parsing them through here
turns a malformed ID into the same 404 a missing or foreign row gets, instead
of an unhandled ValueError surfacing as a 500.
"""
import uuid

from fastapi import HTTPException


def parse_id(value: str, what: str = "Item") -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        raise HTTPException(status_code=404, detail=f"{what} not found")
