"""What can go wrong, told apart by the API's ``X-AlanChand-Error`` header and the HTTP status."""

from __future__ import annotations

from typing import Optional

TOKEN_URL = "https://t.me/alanchand_token_bot?start=sdk_py"
PLANS_URL = "https://alanchand.com/en/media/api?utm_source=pypi&utm_medium=sdk"


class AlanChandError(Exception):
    """Any failure of a request. ``status`` is the HTTP status, ``code`` the API's own word for it."""

    def __init__(self, message: str, *, status: Optional[int] = None, code: Optional[str] = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


class AuthError(AlanChandError):
    """The token is missing, unknown or expired."""


class RateLimitError(AlanChandError):
    """The token's daily or monthly requests are used up."""


class PlanError(AlanChandError):
    """The token's plan does not include this category."""


class RequestError(AlanChandError):
    """The category or one of the symbols is not valid."""


class NotFoundError(AlanChandError):
    """There is no price for the symbol."""


class UnavailableError(AlanChandError):
    """The API cannot answer at the moment; try again later."""


class NetworkError(AlanChandError):
    """The API could not be reached, or the connection broke."""


_GET_TOKEN = f"Get a free 3-day test token: {TOKEN_URL} - Plans: {PLANS_URL}"

_BY_CODE = {
    "no_token": (AuthError, f"The API received no token. {_GET_TOKEN}"),
    "not_found": (AuthError, f"The API does not know this token. {_GET_TOKEN}"),
    "expired": (AuthError, f"This token has expired. Renew it or get a new one: {TOKEN_URL} - Plans: {PLANS_URL}"),
    "daily_limit": (
        RateLimitError,
        f"The daily requests of this token are used up. A larger plan: {TOKEN_URL} - Plans: {PLANS_URL}",
    ),
    "monthly_limit": (
        RateLimitError,
        f"The monthly requests of this token are used up. A larger plan: {TOKEN_URL} - Plans: {PLANS_URL}",
    ),
    "plan_type": (
        PlanError,
        f"The plan of this token does not include this category. Upgrade: {TOKEN_URL} - Plans: {PLANS_URL}",
    ),
}


def missing_token() -> AuthError:
    return AuthError(f"No AlanChand token. Pass token=... or set ALANCHAND_TOKEN. {_GET_TOKEN}", code="no_token")


def from_response(status: int, code: Optional[str], what: str) -> AlanChandError:
    """The error for an answer that is not a 200. ``what`` is the request in words, never the token."""
    if code in _BY_CODE:
        kind, message = _BY_CODE[code]
        return kind(message, status=status, code=code)
    if status == 400:
        return RequestError(f"The API does not accept {what}: check the category and the symbols.", status=status, code=code)
    if status == 404:
        return NotFoundError(f"The API has no price yet for {what}.", status=status, code=code)
    if status == 503:
        return UnavailableError(f"The data for {what} is not ready. Try again later.", status=status, code=code)
    # a refusal the library does not know (a new code, or something between here and the API)
    detail = f" ({code})" if code else ""
    return AlanChandError(
        f"The API refused {what}: HTTP {status}{detail}. About tokens and plans: {PLANS_URL}", status=status, code=code
    )
