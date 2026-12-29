"""Application-wide error rendering.

One rule: a malformed request gets a structured 4xx, never a 500.

A 500 is the hub saying "something went wrong inside me", and for the config
and wiring endpoints that is materially worse than it sounds — the client
cannot tell whether a revision was created, whether a command was queued, or
whether the node is about to be sent something. "Your JSON was wrong" and "the
hub broke" have to be distinguishable.


Why this handler exists
-----------------------
FastAPI's default validation handler echoes the offending input back inside the
error body, and then renders that body with ``json.dumps(allow_nan=False)``.
JSON has no literal for infinity, but ``json.loads`` happily produces one:
``1e400`` parses to ``float('inf')``. So a request body containing an
out-of-range float number made the ERROR HANDLER raise, and a request that
should have been a clean 422 came back as a 500 instead — on every
Pydantic-validated endpoint in the hub, not just the planner's.

The values are replaced rather than dropped so the message still shows the
client what was rejected.
"""

from __future__ import annotations

import math

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


def json_safe(value):
    """The same structure, with anything JSON cannot represent made printable.

    Only non-finite floats and raw bytes need this; everything else in a
    validation error is already a string, a number or a container of them.
    """
    if isinstance(value, float) and not math.isfinite(value):
        return repr(value)
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    if isinstance(value, dict):
        return {str(key): json_safe(entry) for key, entry in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [json_safe(entry) for entry in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    # A validation error may carry the exception that caused it. Its text is
    # useful; the object is not serializable.
    return str(value)


def install_error_handlers(app: FastAPI) -> FastAPI:
    """Register the handlers every NodeGarden app needs. Returns the app."""

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_request: Request,
                                exc: RequestValidationError):
        errors = exc.errors()
        if _request.url.path.startswith("/api/settings/notifications"):
            # Missing fields can attach the entire write-only credential pair.
            return JSONResponse(status_code=422, content={"detail": "Invalid notification request"})
        if _request.url.path.startswith("/api/journal/entries"):
            # Pydantic can attach the entire authored draft to a missing-field
            # error. Diagnostics only need the field and the rejection reason.
            errors = [{k: e[k] for k in ("loc", "type", "msg")} for e in errors]
        return JSONResponse(status_code=422, content={"detail": json_safe(errors)})

    return app
