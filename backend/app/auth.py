# a shared secret between the next route and this process
#
# once deployed the backend has a public address of its own. the per-caller cap
# in ratelimit.py counts x-forwarded-for, which anyone reaching this process
# directly can set to anything, so without this the cap is one curl flag away
# from useless. this is what makes it mean something again: only traffic that
# came through our frontend gets far enough to be counted.

from __future__ import annotations

import secrets

from fastapi import HTTPException, Request

from app.config import get_settings

HEADER = "x-internal-key"


def require(request: Request) -> None:
    expected = get_settings().internal_api_key
    if not expected:
        return

    presented = request.headers.get(HEADER, "")
    # compare_digest rather than ==, which returns as soon as two characters
    # differ and hands the secret over one character at a time to anyone who can
    # measure the reply. bytes because the str form rejects non-ascii input.
    if not secrets.compare_digest(presented.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(401, "not authorised")
