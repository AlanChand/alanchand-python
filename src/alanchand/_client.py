from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import warnings
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Tuple, Union

from ._errors import (
    PLANS_URL,
    AlanChandError,
    AuthError,
    NetworkError,
    NotFoundError,
    PlanError,
    from_response,
    missing_token,
)
from ._version import __version__

API_URL = "https://api.alanchand.com/"

# The API gives Tehran time without a zone. Iran has kept +03:30 all year since 2022, so this
# needs neither the computer's own zone nor a time-zone database (Windows has none).
TEHRAN = timezone(timedelta(hours=3, minutes=30), "Asia/Tehran")

# Prices change every five minutes; 20 seconds more for the new ones to be written.
CACHE_SECONDS = 5 * 60 + 20
MIN_CACHE_SECONDS = 60
# These do not follow the five-minute clock (steel is hourly, the IME and the funds follow their
# markets), so an old updated_at there does not mean that newer prices are waiting.
SLOW_TYPES = {"steel", "ime", "funds"}
SLOW_CACHE_SECONDS = 5 * 60
STALE_SECONDS = 10 * 60

Symbols = Union[str, Iterable[str], None]


class StaleDataWarning(UserWarning):
    """The prices are more than ten minutes old."""


def _parse_time(value: Any) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=TEHRAN)
    except ValueError:
        return None


class Item(Dict[str, Any]):
    """One price: the API's own fields, as a dict."""

    @property
    def updated_at(self) -> Optional[datetime]:
        """When the price was updated (Tehran time), or None for a category that does not say (ime, funds)."""
        return _parse_time(self.get("updated_at"))


class Prices(Dict[str, Item]):
    """A category: symbol -> :class:`Item`."""

    def __init__(self, type: str, items: Dict[str, Item], clock_offset: float = 0.0) -> None:
        super().__init__(items)
        self.type = type
        self._clock_offset = clock_offset

    @property
    def updated_at(self) -> Optional[datetime]:
        """The newest update time among the prices, or None when the category does not give one."""
        times = [t for t in (item.updated_at for item in self.values()) if t is not None]
        return max(times) if times else None

    @property
    def age_seconds(self) -> Optional[float]:
        """How old the prices are now, by the server's clock."""
        updated = self.updated_at
        if updated is None:
            return None
        return max(0.0, time.time() + self._clock_offset - updated.timestamp())


class _Cached(NamedTuple):
    body: str
    until: float  # time.monotonic()
    clock_offset: float  # the server's clock minus this computer's, in seconds


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib would send the Authorization header on to wherever a redirect points."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class AlanChand:
    """Client for https://api.alanchand.com/.

    :param token: your API token; read from the ``ALANCHAND_TOKEN`` environment variable when left out
    :param timeout: seconds to wait for the API
    :param warn_stale: warn (:class:`StaleDataWarning`) when currencies, golds or crypto are more
        than ten minutes old

    Answers are kept in memory until new prices are due, so calling often does not use up the
    token's requests. Keep one client and share it; it is safe to use from several threads.
    """

    __slots__ = ("_token", "_timeout", "_warn_stale", "_url", "_opener", "_cache", "_lock")

    def __init__(self, token: Optional[str] = None, *, timeout: float = 15.0, warn_stale: bool = False) -> None:
        value = (token if token is not None else os.environ.get("ALANCHAND_TOKEN", "")).strip()
        if not value:
            raise missing_token()
        if not re.fullmatch(r"[\x21-\x7e]+", value):
            # said here, without the value: http.client would quote it in its own error
            raise AuthError("The AlanChand token contains characters that a token cannot have.")
        self._token = value
        self._timeout = timeout
        self._warn_stale = warn_stale
        self._url = API_URL
        self._opener = urllib.request.build_opener(_NoRedirect)
        self._cache: Dict[Tuple[str, str], _Cached] = {}
        self._lock = threading.Lock()

    def __repr__(self) -> str:
        return "<AlanChand client>"

    def __getstate__(self) -> None:
        raise TypeError("an AlanChand client holds a token and cannot be pickled; create one where it is needed")

    # -- categories ---------------------------------------------------------------------------

    def get(self, type: str, symbols: Symbols = None) -> Prices:
        """A whole category, or only ``symbols`` of it (a list, or a string with commas)."""
        wanted = _symbol_list(symbols)
        with self._lock:
            whole = self._fresh((type, "all"))
            if whole is not None and wanted is not None:
                prices = _prices(type, whole)
                if all(s in prices for s in wanted):
                    return self._checked(Prices(type, {s: prices[s] for s in wanted}, whole.clock_offset))
            key = (type, "all" if wanted is None else ",".join(wanted))
            entry = self._fresh(key) or self._request(*key)
        return self._checked(_prices(type, entry))

    def currencies(self, symbols: Symbols = None) -> Prices:
        """Currencies on the Tehran free market, in toman."""
        return self.get("currencies", symbols)

    def golds(self, symbols: Symbols = None) -> Prices:
        """Gold and coins in toman; the ounces of gold, silver, platinum, palladium and rhodium in dollars."""
        return self.get("golds", symbols)

    def crypto(self, symbols: Symbols = None) -> Prices:
        """Crypto in dollars (``price``) and toman (``toman``)."""
        return self.get("crypto", symbols)

    def steel(self, symbols: Symbols = None) -> Prices:
        """Steel on the Tehran market by size, in toman a kilogram."""
        return self.get("steel", symbols)

    def ime(self, symbols: Symbols = None) -> Prices:
        """Iran Mercantile Exchange trades; each item says its ``unit``."""
        return self.get("ime", symbols)

    def funds(self, symbols: Symbols = None) -> Prices:
        """Gold and silver funds on the Tehran exchange, in toman a unit."""
        return self.get("funds", symbols)

    def price(self, symbol: str, type: Optional[str] = None) -> Item:
        """One item, such as ``price("usd")``.

        Without ``type`` it is looked up in currencies, then golds, then crypto. ``sek`` is in two
        of them: the Swedish krona comes first, the one-gram coin is ``price("sek", "golds")``.
        """
        wanted = _symbol_list(symbol)
        if wanted is None or len(wanted) != 1:
            raise ValueError("price() takes one symbol; use get() for several")
        name = wanted[0]
        # whole categories, so that asking for one price after another costs one request each five minutes
        types = [type] if type is not None else ["currencies", "golds", "crypto"]
        for category in types:
            try:
                prices = self.get(category)
            except PlanError as error:
                if type is not None or category != "crypto":
                    raise
                raise PlanError(
                    f"'{name}' is not among the currencies or golds, and the plan of this token does not "
                    f"include crypto. Plans: {PLANS_URL}",
                    status=error.status,
                    code=error.code,
                ) from None
            if name in prices:
                return prices[name]
        raise NotFoundError(f"There is no '{name}' in {', '.join(types)}.")

    # -- the request --------------------------------------------------------------------------

    def _fresh(self, key: Tuple[str, str]) -> Optional[_Cached]:
        entry = self._cache.get(key)
        return entry if entry is not None and time.monotonic() < entry.until else None

    def _request(self, type: str, symbols: str) -> _Cached:
        what = f"type={type}" + ("" if symbols == "all" else f" symbols={symbols}")
        request = urllib.request.Request(
            self._url + "?" + urllib.parse.urlencode({"type": type, "symbols": symbols}, safe=","),
            headers={
                "Accept": "application/json",
                "User-Agent": f"alanchand-python/{__version__}",
            },
        )
        # unredirected: never copied to another request
        request.add_unredirected_header("Authorization", f"Bearer {self._token}")
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                body = response.read().decode("utf-8")
                date = response.headers.get("Date")
        except urllib.error.HTTPError as error:
            code = error.headers.get("X-AlanChand-Error") if error.headers else None
            error.close()
            raise from_response(error.code, code.strip() if code else None, what) from None
        except (OSError, HTTPException) as error:
            reason = getattr(error, "reason", None) or error
            raise NetworkError(f"The AlanChand API could not be reached: {reason}") from None
        except UnicodeDecodeError:
            raise AlanChandError(f"The API's answer to {what} is not readable.", status=200) from None

        offset = _clock_offset(date)
        entry = _Cached(body, 0.0, offset)
        prices = _prices(type, entry)  # an answer that cannot be read is not kept
        entry = entry._replace(until=time.monotonic() + _keep_for(type, prices, time.time() + offset))
        self._cache[(type, symbols)] = entry
        return entry

    def _checked(self, prices: Prices) -> Prices:
        if self._warn_stale and prices.type not in SLOW_TYPES:
            age = prices.age_seconds
            if age is not None and age > STALE_SECONDS:
                warnings.warn(
                    f"The {prices.type} prices are {int(age // 60)} minutes old.", StaleDataWarning, stacklevel=_callers_level()
                )
        return prices


def _callers_level() -> int:
    """The warnings stacklevel of the first frame outside this file: the line that asked."""
    level, frame = 1, sys._getframe(1)
    while frame.f_back is not None and frame.f_code.co_filename == __file__:
        level, frame = level + 1, frame.f_back
    return level


def _symbol_list(symbols: Symbols) -> Optional[List[str]]:
    if symbols is None:
        return None
    parts = symbols.split(",") if isinstance(symbols, str) else list(symbols)
    wanted = list(dict.fromkeys(s.strip().lower() for s in parts if s.strip()))
    if not wanted:
        raise ValueError("symbols is empty; leave it out for the whole category")
    return None if wanted == ["all"] else wanted


def _prices(type: str, entry: _Cached) -> Prices:
    try:
        data = json.loads(entry.body)
    except ValueError:
        data = None
    if data == []:  # how PHP writes an empty object
        data = {}
    if not isinstance(data, dict) or not all(isinstance(v, dict) for v in data.values()):
        raise AlanChandError(f"The API's answer to type={type} is not the expected JSON.", status=200)
    return Prices(type, {k: Item(v) for k, v in data.items()}, entry.clock_offset)


def _clock_offset(date: Optional[str]) -> float:
    """From the Date header, so that a computer with a wrong clock keeps answers just as long."""
    try:
        return parsedate_to_datetime(date).timestamp() - time.time() if date else 0.0
    except (TypeError, ValueError, OverflowError):
        return 0.0


def _keep_for(type: str, prices: Prices, now: float) -> float:
    if type in SLOW_TYPES or prices.updated_at is None:
        return SLOW_CACHE_SECONDS
    left = prices.updated_at.timestamp() + CACHE_SECONDS - now
    return min(max(left, MIN_CACHE_SECONDS), CACHE_SECONDS)
