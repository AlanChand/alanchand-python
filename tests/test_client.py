"""Run with: python -m unittest discover -s tests

No request leaves the machine: a small local server answers with made-up prices.
"""

import io
import json
import logging
import os
import pickle
import threading
import time
import traceback
import unittest
import warnings
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock
from urllib.parse import parse_qs, urlparse

import alanchand
from alanchand import _client

TOKEN = "made-up-token"
TEHRAN = timezone(timedelta(hours=3, minutes=30))


def stamp(seconds_ago=0, now=None):
    moment = (now or datetime.now(timezone.utc)) - timedelta(seconds=seconds_ago)
    return moment.astimezone(TEHRAN).strftime("%Y-%m-%d %H:%M:%S")


def currencies(seconds_ago=0):
    at = stamp(seconds_ago)
    return {
        "usd": {"slug": "usd", "name": "دلار آمریکا", "sell": 1000, "buy": 990, "updated_at": at},
        "eur": {"slug": "eur", "name": "یورو", "sell": 1100, "buy": 1090, "updated_at": at},
        "sek": {"slug": "sek", "name": "کرون سوئد", "sell": 100, "buy": 99, "updated_at": at},
    }


class Server:
    """Answers every request with ``reply`` and remembers what was asked."""

    def __init__(self):
        outer = self
        self.requests = []
        self.reply = lambda query: (200, {}, {})

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                query = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
                outer.requests.append((self.path, query, dict(self.headers)))
                status, headers, body = outer.reply(query)
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response_only(status)
                headers = {"Date": format_datetime(datetime.now(timezone.utc), usegmt=True), **headers}
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.http = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}/"
        threading.Thread(target=self.http.serve_forever, args=(0.01,), daemon=True).start()

    def close(self):
        self.http.shutdown()
        self.http.server_close()


class ClientTest(unittest.TestCase):
    def setUp(self):
        self.server = Server()
        self.addCleanup(self.server.close)
        for patch in (mock.patch.dict(os.environ), mock.patch.object(_client, "API_URL", self.server.url)):
            patch.start()
            self.addCleanup(patch.stop)
        os.environ.pop("ALANCHAND_TOKEN", None)
        self.client = alanchand.AlanChand(TOKEN)

    def answer(self, body, status=200, **headers):
        self.server.reply = lambda query: (status, {k.replace("_", "-"): v for k, v in headers.items()}, body)

    def by_type(self, answers):
        self.server.reply = lambda query: answers[query["type"]]

    def error(self, call, kind):
        with self.assertRaises(alanchand.AlanChandError) as caught:
            call()
        self.assertIs(type(caught.exception), kind)
        text = "".join(traceback.format_exception(kind, caught.exception, caught.exception.__traceback__))
        self.assertNotIn(TOKEN, text)
        return caught.exception

    # -- the token

    def test_token_goes_in_the_header_only(self):
        self.answer(currencies())
        self.client.currencies()
        path, query, headers = self.server.requests[0]
        self.assertEqual(headers["Authorization"], f"Bearer {TOKEN}")
        self.assertNotIn("token", path)
        self.assertEqual(query, {"type": "currencies", "symbols": "all"})
        self.assertEqual(headers["User-Agent"], f"alanchand-python/{alanchand.__version__}")

    def test_token_from_the_environment(self):
        os.environ["ALANCHAND_TOKEN"] = " from-env\n"
        self.answer(currencies())
        alanchand.AlanChand().currencies()
        self.assertEqual(self.server.requests[0][2]["Authorization"], "Bearer from-env")

    def test_no_token(self):
        for value in (None, "", "  "):
            error = self.error(lambda: alanchand.AlanChand(value), alanchand.AuthError)
            self.assertIn("?start=sdk_py", str(error))
            self.assertIn("/en/media/api", str(error))

    def test_a_token_that_cannot_be_a_header_is_not_quoted(self):
        for bad in ("secret\r\nX: 1", "secret token", "رمزsecret"):
            with self.assertRaises(alanchand.AuthError) as caught:
                alanchand.AlanChand(bad)
            self.assertNotIn("secret", str(caught.exception))

    def test_token_is_in_no_repr_log_or_pickle(self):
        out = io.StringIO()
        logger = logging.Logger("t")
        logger.addHandler(logging.StreamHandler(out))
        logger.info("%s %r", self.client, self.client)
        self.answer(currencies())
        logger.info("%r", self.client.currencies())
        self.assertNotIn(TOKEN, out.getvalue())
        self.assertFalse(hasattr(self.client, "__dict__"))
        with self.assertRaises(TypeError):
            pickle.dumps(self.client)

    def test_a_redirect_is_not_followed(self):
        other = Server()
        self.addCleanup(other.close)
        self.answer({}, status=302, Location=other.url)
        self.assertEqual(self.error(self.client.currencies, alanchand.AlanChandError).status, 302)
        self.assertEqual(other.requests, [])

    # -- answers

    def test_prices(self):
        self.answer(currencies(30))
        prices = self.client.currencies()
        self.assertEqual(prices["usd"]["sell"], 1000)
        self.assertEqual(prices["usd"]["name"], "دلار آمریکا")
        self.assertEqual(prices.updated_at.utcoffset(), timedelta(hours=3, minutes=30))
        self.assertAlmostEqual(prices.age_seconds, 30, delta=3)
        self.assertEqual(prices["usd"].updated_at, prices.updated_at)

    @unittest.skipUnless(hasattr(time, "tzset"), "needs tzset")
    def test_the_computers_time_zone_does_not_matter(self):
        self.addCleanup(time.tzset)
        for zone in ("America/Los_Angeles", "Asia/Tokyo", "Asia/Tehran"):
            os.environ["TZ"] = zone
            time.tzset()
            client = alanchand.AlanChand(TOKEN)
            self.answer(currencies(100))
            self.assertAlmostEqual(client.currencies().age_seconds, 100, delta=3)
        os.environ.pop("TZ")

    def test_a_category_without_updated_at(self):
        self.answer({"ayar": {"slug": "ayar", "price": 5, "trade_date": "2026-01-01"}})
        prices = self.client.funds()
        self.assertIsNone(prices.updated_at)
        self.assertIsNone(prices.age_seconds)
        self.assertIsNone(prices["ayar"].updated_at)

    def test_an_empty_category(self):
        self.answer([])
        self.assertEqual(self.client.steel(), {})

    def test_an_answer_that_is_not_the_api(self):
        for body in (b"<html>", b"", b"[1]", b'"x"', b'{"usd": 1}', b"\xff\xfe"):
            self.answer(body)
            self.error(self.client.currencies, alanchand.AlanChandError)
        self.answer(currencies())
        self.assertIn("usd", self.client.currencies())  # none of them was kept

    def test_symbols(self):
        self.answer({"usd": currencies()["usd"]})
        for symbols in ("usd", " USD ", ["usd"], ("usd", "usd")):
            self.client.get("currencies", symbols)
        self.assertEqual([r[1]["symbols"] for r in self.server.requests], ["usd"])
        with self.assertRaises(ValueError):
            self.client.get("currencies", [])

    # -- one price

    def test_price_looks_through_the_categories(self):
        self.by_type(
            {
                "currencies": (200, {}, currencies()),
                "golds": (200, {}, {"sekkeh": {"price": 7, "updated_at": stamp()}, "sek": {"price": 8, "updated_at": stamp()}}),
                "crypto": (200, {}, {"btc": {"price": 9, "toman": 9000, "updated_at": stamp()}}),
            }
        )
        self.assertEqual(self.client.price("USD")["sell"], 1000)
        self.assertEqual(self.client.price("sekkeh")["price"], 7)
        self.assertEqual(self.client.price("btc")["toman"], 9000)
        self.assertEqual(self.client.price("sek")["sell"], 100)
        self.assertEqual(self.client.price("sek", "golds")["price"], 8)
        self.error(lambda: self.client.price("nope"), alanchand.NotFoundError)
        self.assertEqual(len(self.server.requests), 3)
        with self.assertRaises(ValueError):
            self.client.price("usd,eur")

    def test_price_on_a_plan_without_crypto(self):
        self.by_type(
            {
                "currencies": (200, {}, currencies()),
                "golds": (200, {}, {}),
                "crypto": (403, {"X-AlanChand-Error": "plan_type"}, {"error": "…"}),
            }
        )
        self.assertIn("'btc'", str(self.error(lambda: self.client.price("btc"), alanchand.PlanError)))

    # -- errors

    def test_refusals_are_told_apart_by_the_header(self):
        expected = {
            "no_token": (401, alanchand.AuthError),
            "not_found": (401, alanchand.AuthError),
            "expired": (401, alanchand.AuthError),
            "daily_limit": (401, alanchand.RateLimitError),
            "monthly_limit": (401, alanchand.RateLimitError),
            "plan_type": (403, alanchand.PlanError),
        }
        for code, (status, kind) in expected.items():
            self.answer({"error": "متن فارسی"}, status=status, X_AlanChand_Error=code)
            error = self.error(self.client.currencies, kind)
            self.assertEqual((error.status, error.code), (status, code))
            self.assertIn("https://t.me/alanchand_token_bot?start=sdk_py", str(error))
            self.assertIn("https://alanchand.com/en/media/api", str(error))

    def test_a_missing_or_unknown_header_is_a_general_error(self):
        for status, headers in ((401, {}), (403, {}), (401, {"X_AlanChand_Error": "new_reason"}), (500, {}), (502, {})):
            self.answer(b"<html>", status=status, **headers)
            error = self.error(self.client.currencies, alanchand.AlanChandError)
            self.assertEqual((error.status, error.code), (status, headers.get("X_AlanChand_Error")))

    def test_other_statuses(self):
        for status, kind in (
            (400, alanchand.RequestError),
            (404, alanchand.NotFoundError),
            (503, alanchand.UnavailableError),
        ):
            self.answer({"error": "…"}, status=status)
            self.assertEqual(self.error(self.client.currencies, kind).status, status)

    def test_no_connection(self):
        self.server.close()
        self.error(self.client.currencies, alanchand.NetworkError)

    def test_timeout(self):
        self.server.reply = lambda query: (time.sleep(1), (200, {}, {}))[1]
        self.error(alanchand.AlanChand(TOKEN, timeout=0.2).currencies, alanchand.NetworkError)

    # -- the cache

    def kept_for(self, type, body, date=None):
        client = alanchand.AlanChand(TOKEN)
        self.answer(body, **({"Date": date} if date else {}))
        client.get(type)
        return client._cache[(type, "all")].until - time.monotonic()

    def test_how_long_an_answer_is_kept(self):
        self.assertAlmostEqual(self.kept_for("currencies", currencies(0)), 320, delta=3)
        self.assertAlmostEqual(self.kept_for("currencies", currencies(200)), 120, delta=3)
        self.assertAlmostEqual(self.kept_for("currencies", currencies(310)), 60, delta=1)
        self.assertAlmostEqual(self.kept_for("currencies", currencies(86400)), 60, delta=1)
        self.assertAlmostEqual(self.kept_for("steel", {"rebar": {"updated_at": stamp(3000)}}), 300, delta=1)
        self.assertAlmostEqual(self.kept_for("funds", {"ayar": {"price": 1}}), 300, delta=1)

    def test_a_wrong_clock_on_this_computer(self):
        server_now = datetime.now(timezone.utc) + timedelta(hours=5)
        body = {"usd": {"updated_at": stamp(200, now=server_now)}}
        self.assertAlmostEqual(self.kept_for("currencies", body, format_datetime(server_now, usegmt=True)), 120, delta=3)
        self.assertAlmostEqual(self.kept_for("currencies", body, "nonsense"), 320, delta=1)  # never longer

    def test_the_cache_is_used_and_runs_out(self):
        self.answer(currencies())
        self.client.currencies()
        self.client.currencies(["usd", "eur"])
        self.client.price("usd")
        self.assertEqual(len(self.server.requests), 1)
        with mock.patch.object(_client.time, "monotonic", return_value=time.monotonic() + 321):
            self.client.currencies()
        self.assertEqual(len(self.server.requests), 2)

    def test_a_symbol_the_kept_category_lacks_is_asked(self):
        self.answer(currencies())
        self.client.currencies()
        self.answer({"error": "…"}, status=400)
        self.error(lambda: self.client.currencies("nope"), alanchand.RequestError)

    def test_changing_an_answer_does_not_change_the_cache(self):
        self.answer(currencies())
        self.client.currencies()["usd"]["sell"] = 1
        self.assertEqual(self.client.currencies()["usd"]["sell"], 1000)

    def test_errors_are_not_kept(self):
        self.answer({}, status=503)
        self.error(self.client.currencies, alanchand.UnavailableError)
        self.answer(currencies())
        self.assertIn("usd", self.client.currencies())

    def test_threads_share_one_request(self):
        self.answer(currencies())
        threads = [threading.Thread(target=self.client.currencies) for _ in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(self.server.requests), 1)

    # -- stale prices

    def test_stale_warning_is_optional(self):
        self.answer(currencies(1200))
        with warnings.catch_warnings(record=True) as seen:
            warnings.simplefilter("always")
            self.client.currencies()
            self.assertEqual(seen, [])
            alanchand.AlanChand(TOKEN, warn_stale=True).currencies()
        self.assertEqual([w.category for w in seen], [alanchand.StaleDataWarning])
        self.assertEqual(seen[0].filename, __file__)


if __name__ == "__main__":
    unittest.main()
