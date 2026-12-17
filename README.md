# alanchand

Official Python client for the [AlanChand](https://alanchand.com/en) Iran price API: Tehran free-market dollar, gold, coin and crypto rates.

[فارسی](#فارسی)

```sh
pip install alanchand
```

```python
from alanchand import AlanChand

client = AlanChand("YOUR_TOKEN")  # or set ALANCHAND_TOKEN and call AlanChand()
print(client.price("usd")["sell"], "toman")
```

Python 3.9 or newer, no dependencies. The library sends nothing but your request: no telemetry.

## Get a token

The API is a paid service. A test token is free for 3 days, once per Telegram account: [@alanchand_token_bot](https://t.me/alanchand_token_bot?start=sdk_py).

| Plan | Requests a day | Data |
|---|---|---|
| Basic | 1,000 | currencies, gold and coins |
| Pro | 3,000 | every category |
| High volume | 15,000 | every category |

Current prices are on the [API page](https://alanchand.com/en/media/api?utm_source=pypi&utm_medium=sdk). Keep the token out of your code and repository; the `ALANCHAND_TOKEN` environment variable is the usual place.

## Categories

```python
client.currencies()                # the whole category, a dict: symbol -> item
client.currencies(["usd", "eur"])  # only these
client.golds()
client.crypto()
client.steel()
client.ime()
client.funds()

client.price("sekkeh")["price"]    # one item, from currencies, golds or crypto
```

An item is a dict with the API's own fields. `name` is in Persian.

| Category | Fields to start with | Unit |
|---|---|---|
| `currencies` | `sell`, `buy`, `open`, `high`, `low`, `dayChange` | toman. `iqd`, `amd`, `jpy`, `krw` and `syp` are the price of **100** units |
| `golds` | `price`, `open`, `high`, `low`, `dayChange`, `bubble` | toman: `18ayar` a gram, `abshodeh` a mesghal, the coins each. The ounces `usd_xau`, `xag`, `xpt`, `xpd`, `xrh` are in **US dollars** |
| `crypto` | `price`, `toman`, `change_24h` | `price` in US dollars, `toman` in toman |
| `steel` | `sizes` → `price`, `low`, `high` | toman a kilogram |
| `ime` | `price`, `low`, `high`, `traded_tonnes`, `trade_date` | toman, a kilogram or a tonne: see `unit` |
| `funds` | `price`, `nav`, `bubble_per`, `trade_date` | toman a fund unit |

One toman is 10 rials. `dayChange`, `change_24h` and `bubble_per` are percentages.

`sek` is two things: the Swedish krona in `currencies` and the one-gram coin in `golds`. `price("sek")` is the krona; ask for the coin with `price("sek", "golds")`.

## How fresh a price is

```python
prices = client.currencies()
prices.updated_at    # datetime in Tehran time
prices.age_seconds   # how old the prices are now
```

Currencies, gold and crypto change every 5 minutes. `ime` and `funds` carry a `trade_date` instead of an update time, so both values are `None` there. `AlanChand(warn_stale=True)` warns when prices are more than 10 minutes old.

Answers are kept in memory until new ones are due, so calling often does not use up your requests: about 288 a day for a category that is always in use. Create one client and share it (it is safe to use from several threads).

## Errors

Every error is an `AlanChandError` with `status` (HTTP) and `code` (the API's reason, when it gives one).

| Error | When |
|---|---|
| `AuthError` | the token is missing, unknown or expired |
| `RateLimitError` | the daily or monthly requests are used up (`daily_limit`, `monthly_limit`) |
| `PlanError` | your plan does not include the category |
| `RequestError` | the category or a symbol is not valid |
| `NotFoundError` | there is no price for the symbol |
| `UnavailableError` | the data is not ready; try again later |
| `NetworkError` | the API could not be reached |

## Showing the prices

You may show the prices inside your own software, app or website when "Source: AlanChand", with a link to https://alanchand.com, is visible beside them. Passing them on as an API, a feed or raw files is not allowed without a separate agreement. These are the [terms of use](https://alanchand.com/en/privacy#terms). The MIT license covers this library's code, not the data.

## فارسی

کتابخانهٔ رسمی پایتون برای API قیمت [الان‌چند](https://alanchand.com): دلار و ارز، طلا و سکه، ارز دیجیتال، آهن‌آلات، بورس کالا و صندوق‌های طلا و نقره.

```python
from alanchand import AlanChand

client = AlanChand("YOUR_TOKEN")
print(client.price("usd")["sell"])
```

- **توکن:** API پولی است. توکن آزمایشی ۳ روزه رایگان است و از [ربات تلگرام](https://t.me/alanchand_token_bot?start=sdk_py) گرفته می‌شود. پلن‌ها و قیمت‌ها در [صفحهٔ API](https://alanchand.com/media/api?utm_source=pypi&utm_medium=sdk) است.
- **واحد:** قیمت‌ها به تومان است، جز انس‌ها و فیلد `price` ارز دیجیتال که به دلار است. دینار عراق، درام ارمنستان، ین، وون و لیر سوریه قیمت ۱۰۰ واحد است.
- **نمایش:** کنار قیمت‌ها «منبع: الان‌چند» با لینک دیده شود. بازنشر عمومی و دادن دادهٔ خام به دیگران بدون توافق جداگانه مجاز نیست ([شرایط استفاده](https://alanchand.com/privacy#terms)).
