"""Meta ads: the exact actions that can be requested, their payload rules, and how results are read.

Tool slugs and inputs come from Composio's `metaads` toolkit (version 20261211_00).

How money stays safe:
    1. A campaign is built PAUSED (the capability registry refuses anything else), with the daily
       budget on the campaign. The ad set and ad under it are ACTIVE, but a paused campaign spends nothing.
    2. Turning it on is one approved call: the campaign's status becomes ACTIVE.
    3. Right before that call, services/ad_campaigns re-reads the campaign from Meta and stops if
       its budget, dates or ad set differ from what the user approved, or if it breaks the
       workspace's daily limit.

Budgets are kept as whole minor units (cents), the way Meta returns them. Composio's create tool
takes the amount in the account currency, so every budget is read back after it is set.
"""

import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlsplit

from cognitive_mesh.integrations import media

TOOLKIT = "metaads"
APP = "Meta Ads"
WRITE_SCOPES = ("ads_management",)

LAUNCH_ACTION = "meta_ads.launch_campaign"
CHANGE_ACTION = "meta_ads.change_campaign"
DELETE_ACTION = "meta_ads.delete_campaign"

ACCOUNTS_TOOL = "METAADS_GET_AD_ACCOUNTS"
PAGES_TOOL = "METAADS_LIST_PROMOTABLE_PAGES"
CAMPAIGNS_TOOL = "METAADS_LIST_CAMPAIGNS"
AD_SETS_TOOL = "METAADS_READ_ADSETS"
SEARCH_TOOL = "METAADS_LIST_TARGETING_SEARCH"
INSIGHTS_TOOL = "METAADS_GET_INSIGHTS"
CREATE_CAMPAIGN_TOOL = "METAADS_CREATE_CAMPAIGN"
CREATE_AD_SET_TOOL = "METAADS_CREATE_AD_SET"
CREATE_AD_TOOL = "METAADS_CREATE_AD"
STATUS_TOOL = "METAADS_SET_AD_OBJECT_STATUS"
UPDATE_TOOL = "METAADS_UPDATE_CAMPAIGN"
DELETE_TOOL = "METAADS_DELETE_CAMPAIGN"

IMAGE_TYPES = frozenset({"image/jpeg", "image/png"})
MAX_IMAGE_BYTES = 30 * 1024 * 1024
MAX_MESSAGE_CHARS = 2200
MAX_DAYS = 90
PAGE_LIMIT = 100
ACTIVE_ACCOUNT = 1  # Meta's account_status for an account that can run ads

# Goals that need nothing but a Page and a link. Leads and sales also need a form or a pixel.
GOALS: dict[str, dict[str, str]] = {
    "traffic": {"objective": "OUTCOME_TRAFFIC", "optimization_goal": "LINK_CLICKS"},
    "awareness": {"objective": "OUTCOME_AWARENESS", "optimization_goal": "REACH"},
    "engagement": {"objective": "OUTCOME_ENGAGEMENT", "optimization_goal": "POST_ENGAGEMENT"},
}
BUTTONS = frozenset({
    "NO_BUTTON", "BOOK_NOW", "CONTACT_US", "DONATE_NOW", "DOWNLOAD", "GET_OFFER", "LEARN_MORE",
    "SIGN_UP", "SHOP_NOW", "SUBSCRIBE", "WATCH_MORE",
})
SPECIAL_CATEGORIES = {
    "none": "NONE", "housing": "HOUSING", "credit": "CREDIT", "employment": "EMPLOYMENT",
}
GENDERS = {"all": None, "men": [1], "women": [2]}

# Meta's currencies without minor units (offset 1). Everything else uses hundredths. A wrong entry
# can't overspend: the budget read back from Meta would not match, and the launch is refused.
_NO_MINOR_UNITS = frozenset({
    "CLP", "COP", "CRC", "HUF", "ISK", "IDR", "JPY", "KRW", "PYG", "TWD", "VND",
})

_NUMERIC = re.compile(r"^[0-9]{1,32}$")
_ACCOUNT = re.compile(r"^act_[0-9]{1,32}$")
_CURRENCY = re.compile(r"^[A-Z]{3}$")
_COUNTRY = re.compile(r"^[A-Z]{2}$")


class InvalidAdError(ValueError):
    """The requested ad or campaign does not meet the rules. The message is safe to show."""


# ---------- money ----------
def _offset(currency: str) -> int:
    if not _CURRENCY.match(currency):
        raise InvalidAdError("A three-letter currency code is required")
    return 1 if currency in _NO_MINOR_UNITS else 100


def to_minor(amount: Any, currency: str) -> int:
    """A plain amount (20, "20.50") as whole minor units. Refuses amounts that don't fit."""
    try:
        minor = Decimal(str(amount)) * _offset(currency)
        whole = int(minor)
    except (InvalidOperation, ValueError, OverflowError) as exc:
        raise InvalidAdError("The budget must be a plain amount such as 20 or 20.50") from exc
    if minor != whole or whole <= 0:
        raise InvalidAdError(f"The budget must be a positive amount in whole {currency} units")
    return whole


def from_minor(minor: int, currency: str) -> int | float:
    """The amount in account currency, as Composio's budget fields take it."""
    amount = Decimal(minor) / _offset(currency)
    return int(amount) if amount == amount.to_integral_value() else float(amount)


def money(minor: int, currency: str) -> str:
    digits = 0 if _offset(currency) == 1 else 2
    return f"{currency} {Decimal(minor) / _offset(currency):,.{digits}f}"


# ---------- reading Meta's answers ----------
def _body(data: Any) -> dict[str, Any]:
    if isinstance(data, dict) and isinstance(data.get("response_data"), dict):
        data = data["response_data"]
    return data if isinstance(data, dict) else {}


def _rows(data: Any, key: str = "data") -> list[dict[str, Any]]:
    body = _body(data)
    rows = body.get(key)
    if isinstance(rows, dict):
        rows = rows.get(key)
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise InvalidAdError("Meta returned a list I couldn't read")
    return rows


def has_more(data: Any) -> bool:
    body = _body(data)
    paging = body.get("paging")
    return bool(
        body.get("paging_next") or body.get("has_more")
        or (isinstance(paging, dict) and paging.get("next"))
    )


def accounts_from(data: Any) -> list[dict[str, Any]]:
    accounts = []
    for row in _rows(data):
        account_id = str(row.get("id") or "")
        if not account_id.startswith("act_"):
            account_id = f"act_{row.get('account_id') or account_id}"
        currency = str(row.get("currency") or "").upper()
        if _ACCOUNT.match(account_id) and _CURRENCY.match(currency):
            accounts.append({
                "id": account_id,
                "name": str(row.get("name") or account_id),
                "currency": currency,
                "timezone": str(row.get("timezone_name") or "UTC"),
                "usable": str(row.get("account_status")) == str(ACTIVE_ACCOUNT),
            })
    return accounts


def pages_from(data: Any) -> list[dict[str, str]]:
    return [
        {"id": str(row.get("id")), "name": str(row.get("name") or row.get("id"))}
        for row in _rows(data, "promotable_pages")
        if _NUMERIC.match(str(row.get("id") or ""))
    ]


def _minor(value: Any) -> int | None:
    """Meta returns budgets as text in minor units; "0" and missing both mean "not set"."""
    try:
        number = int(str(value))
    except ValueError:
        return None
    return number or None


def campaigns_from(data: Any) -> list[dict[str, Any]]:
    return [
        {
            "id": str(row["id"]),
            "name": str(row.get("name") or ""),
            "status": str(row.get("status") or ""),
            "effective_status": str(row.get("effective_status") or row.get("status") or ""),
            "objective": str(row.get("objective") or ""),
            "daily_budget": _minor(row.get("daily_budget")),
            "lifetime_budget": _minor(row.get("lifetime_budget")),
        }
        for row in _rows(data)
        if _NUMERIC.match(str(row.get("id") or ""))
    ]


def ad_sets_from(data: Any) -> list[dict[str, Any]]:
    return [
        {
            "id": str(row.get("id") or ""),
            "campaign_id": str(row.get("campaign_id") or (row.get("campaign") or {}).get("id") or ""),
            "effective_status": str(row.get("effective_status") or row.get("status") or ""),
            "daily_budget": _minor(row.get("daily_budget")),
            "lifetime_budget": _minor(row.get("lifetime_budget")),
            "end_time": parse_time(row.get("end_time")),
        }
        for row in _rows(data)
    ]


def parse_time(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).astimezone(UTC)


def created_id(data: Any) -> str:
    value = str(_body(data).get("id") or "")
    if not _NUMERIC.match(value):
        raise InvalidAdError("Meta returned no usable id")
    return value


def succeeded(data: Any) -> str | None:
    """Status, update and delete calls answer only {"success": true}, with no id."""
    return "done" if _body(data).get("success") is True else None


def manager_url(_data: Any, result: str | None) -> str | None:
    return "https://adsmanager.facebook.com/adsmanager/manage/campaigns" if result else None


# ---------- read arguments ----------
def accounts_arguments() -> dict[str, Any]:
    return {"limit": PAGE_LIMIT, "fields": "id,account_id,name,currency,account_status,timezone_name"}


def pages_arguments(account_id: str) -> dict[str, Any]:
    return {"ad_account_id": account_id, "limit": PAGE_LIMIT, "fields": ["id", "name"]}


def campaigns_arguments(account_id: str, *, active_only: bool = False) -> dict[str, Any]:
    arguments: dict[str, Any] = {
        "ad_account_id": account_id,
        "limit": PAGE_LIMIT,
        "fields": [
            "id", "name", "status", "effective_status", "objective", "daily_budget",
            "lifetime_budget",
        ],
    }
    if active_only:
        arguments["effective_status"] = ["ACTIVE"]
    return arguments


def ad_sets_arguments(account_id: str, *, active_only: bool = False) -> dict[str, Any]:
    arguments: dict[str, Any] = {
        "ad_account_id": account_id,
        "limit": PAGE_LIMIT,
        "fields": [
            "id", "campaign_id", "status", "effective_status", "daily_budget", "lifetime_budget",
            "end_time",
        ],
    }
    if active_only:
        arguments["effective_status"] = ["ACTIVE"]
    return arguments


def audience_options(data: Any, kind: str) -> list[dict[str, str]]:
    """Cities or interests from Meta's search, with enough detail to tell them apart."""
    options = []
    for row in _rows(data):
        option_id = str((row.get("key") if kind == "city" else row.get("id")) or "")
        if not _NUMERIC.match(option_id) or not row.get("name"):
            continue
        place = [str(row[k]) for k in ("region", "country_name") if row.get(k)]
        size = row.get("audience_size_upper_bound")
        detail = f", {', '.join(place)}" if place else f", up to {size} people" if size else ""
        options.append({"id": option_id, "name": str(row["name"]), "detail": detail})
    return options


_METRICS = (
    ("spend", "spent"), ("impressions", "views"), ("reach", "people reached"),
    ("clicks", "clicks"), ("ctr", "CTR %"), ("cpc", "CPC"), ("cpm", "CPM"),
    ("frequency", "frequency"),
)


def insights_arguments(account_id: str, level: str, period: str) -> dict[str, Any]:
    return {
        "object_id": account_id,
        "level": level,
        "date_preset": period,
        "limit": PAGE_LIMIT,
        "fields": [f"{level}_name", *(name for name, _label in _METRICS)],
    }


def describe_insights(data: Any, level: str, currency: str) -> list[str]:
    """One line per campaign or ad. Missing numbers are left out, never shown as zero."""
    lines = []
    for row in _rows(data):
        numbers = [f"{label} {row[name]}" for name, label in _METRICS if row.get(name) is not None]
        name = row.get(f"{level}_name") or f"unnamed {level}"
        lines.append(f"- {name} ({currency}): {', '.join(numbers) or 'no numbers yet'}")
    return lines


def mentions_number(text: str, number: str) -> bool:
    """Whether `number` stands alone: 20 is in "20$ a day" but not in "120" or "20.5"."""
    return bool(re.search(rf"(?<![\d.,]){re.escape(number)}(?!\d|[.,]\d)", text))


# ---------- the ad and the plan ----------
def check_ad(ad: dict[str, Any]) -> None:
    """The ad itself: text, image, link and button."""
    if set(ad) != {"message", "image", "website_url", "button"}:
        raise InvalidAdError("Unexpected ad fields")
    message = ad["message"]
    if not isinstance(message, str) or not message.strip() or len(message) > MAX_MESSAGE_CHARS:
        raise InvalidAdError(f"The ad text must have 1 to {MAX_MESSAGE_CHARS} characters")
    try:
        media.check_image_record(ad["image"])
    except ValueError as exc:
        raise InvalidAdError(str(exc)) from exc
    if ad["image"]["content_type"] not in IMAGE_TYPES:
        raise InvalidAdError("Meta ads accept JPEG or PNG images")
    check_link(ad["website_url"])
    if ad["button"] not in BUTTONS:
        raise InvalidAdError(f"The button must be one of: {', '.join(sorted(BUTTONS))}")


def check_link(url: Any) -> None:
    parts = urlsplit(url) if isinstance(url, str) and len(url) <= 2000 else None
    if parts is None or parts.scheme != "https" or not parts.hostname or "." not in parts.hostname:
        raise InvalidAdError("The ad needs the https:// link people open when they tap it")


def check_audience(audience: dict[str, Any], category: str) -> None:
    keys = {"countries", "cities", "radius_miles", "age_min", "age_max", "gender", "interests"}
    if set(audience) != keys:
        raise InvalidAdError("Unexpected audience fields")
    countries, cities = audience["countries"], audience["cities"]
    if bool(countries) == bool(cities):
        raise InvalidAdError("Choose either countries or cities for the audience")
    if not all(isinstance(c, str) and _COUNTRY.match(c) for c in countries):
        raise InvalidAdError("Countries must be two-letter codes such as PK or US")
    for item in (*cities, *audience["interests"]):
        if not isinstance(item, dict) or set(item) != {"id", "name"}:
            raise InvalidAdError("Cities and interests must come from Meta's own search")
    low, high = audience["age_min"], audience["age_max"]
    if not (isinstance(low, int) and isinstance(high, int) and 18 <= low <= high <= 65):
        raise InvalidAdError("Ages must be between 18 and 65")
    if audience["gender"] not in GENDERS:
        raise InvalidAdError('Gender must be "all", "men" or "women"')
    if cities and not 10 <= int(audience["radius_miles"] or 0) <= 50:
        raise InvalidAdError("The radius around a city must be 10 to 50 miles")
    if category != "none" and (low, high, audience["gender"]) != (18, 65, "all"):
        raise InvalidAdError(
            "Meta does not allow age or gender targeting for housing, credit or job ads"
        )


def targeting(audience: dict[str, Any]) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "age_min": audience["age_min"],
        "age_max": audience["age_max"],
        # Off, so Meta shows the ad only to the audience the user approved.
        "targeting_automation": {"advantage_audience": 0},
    }
    if audience["cities"]:
        spec |= {
            "locations": [city["id"] for city in audience["cities"]],
            "location_type": "cities",
            "location_radius": audience["radius_miles"],
        }
    else:
        spec |= {"locations": audience["countries"], "location_type": "countries"}
    if GENDERS[audience["gender"]]:
        spec["genders"] = GENDERS[audience["gender"]]
    if audience["interests"]:
        spec["interests"] = audience["interests"]
    return spec


def describe_audience(audience: dict[str, Any]) -> str:
    if audience["cities"]:
        names = ", ".join(city["name"] for city in audience["cities"])
        where = f"{names} (+{audience['radius_miles']} miles)"
    else:
        where = ", ".join(audience["countries"])
    who = {"all": "everyone", "men": "men", "women": "women"}[audience["gender"]]
    top = "65+" if audience["age_max"] == 65 else str(audience["age_max"])
    text = f"{who} aged {audience['age_min']} to {top} in {where}"
    if audience["interests"]:
        text += f", interested in {', '.join(i['name'] for i in audience['interests'])}"
    return text


# ---------- building the paused campaign ----------
def campaign_arguments(
    *, account: dict[str, Any], name: str, goal: str, budget_minor: int, category: str
) -> dict[str, Any]:
    return {
        "account_id": account["id"],
        "name": name,
        "objective": GOALS[goal]["objective"],
        "status": "PAUSED",
        "daily_budget": from_minor(budget_minor, account["currency"]),
        "bid_strategy": "LOWEST_COST_WITHOUT_CAP",
        "special_ad_categories": [SPECIAL_CATEGORIES[category]],
    }


def ad_set_arguments(
    *, account: dict[str, Any], campaign_id: str, name: str, goal: str, page_id: str,
    audience: dict[str, Any], start: str, end: str,
) -> dict[str, Any]:
    arguments: dict[str, Any] = {
        "account_id": account["id"],
        "campaign_id": campaign_id,
        "name": f"{name} - audience",
        "status": "ACTIVE",  # nothing runs while its campaign is paused
        "optimization_goal": GOALS[goal]["optimization_goal"],
        "billing_event": "IMPRESSIONS",
        "targeting": targeting(audience),
        "start_time": start,
        "end_time": end,
    }
    if goal != "traffic":
        arguments["promoted_object"] = {"page_id": page_id}
    return arguments


def ad_arguments(
    *, account: dict[str, Any], ad_set_id: str, name: str, page_id: str, ad: dict[str, Any]
) -> dict[str, Any]:
    return {
        "ad_account_id": account["id"],
        "ad_set_id": ad_set_id,
        "name": f"{name} - ad",
        "status": "ACTIVE",  # nothing runs while its campaign is paused
        "creative": {
            "type": "IMAGE",
            "page_id": page_id,
            "message": ad["message"],
            "website_url": ad["website_url"],
            "image_url": ad["image"]["url"],
            "call_to_action": ad["button"],
        },
    }


def schedule(start: datetime, days: int) -> dict[str, Any]:
    if not isinstance(days, int) or not 1 <= days <= MAX_DAYS:
        raise InvalidAdError(f"A campaign can run for 1 to {MAX_DAYS} days")
    start = start.astimezone(UTC).replace(microsecond=0)
    end = start + timedelta(days=days)
    return {"start": start.isoformat(), "end": end.isoformat(), "days": days}


# ---------- approved payloads ----------
def _check_campaign(campaign: Any) -> None:
    if not isinstance(campaign, dict) or set(campaign) != {"id", "name"}:
        raise InvalidAdError("A campaign is required")
    if not _NUMERIC.match(str(campaign["id"])):
        raise InvalidAdError("A valid campaign id is required")


def _check_account(account: Any) -> None:
    if not isinstance(account, dict) or set(account) != {"id", "name", "currency"}:
        raise InvalidAdError("An ad account is required")
    if not _ACCOUNT.match(str(account["id"])):
        raise InvalidAdError("A valid ad account id is required")
    _offset(str(account["currency"]))


def _check_budget(minor: Any) -> None:
    if not isinstance(minor, int) or isinstance(minor, bool) or minor <= 0:
        raise InvalidAdError("A daily budget is required")


def _texts(payload: dict[str, Any]) -> dict[str, str | None]:
    """The amounts as the approval card shows them. Validation rebuilds them, so the card can
    never show a different amount from the one being approved."""
    currency = payload["account"]["currency"]
    texts: dict[str, str | None] = {}
    for name in ("budget_minor", "old_budget_minor"):
        if name in payload:
            minor = payload[name]
            texts[name.replace("_minor", "")] = money(minor, currency) if minor else None
    details = payload.get("details")
    if details:
        texts["total"] = money(payload["budget_minor"] * details["schedule"]["days"], currency)
    return texts


def _check_texts(payload: dict[str, Any]) -> None:
    if payload["texts"] != _texts(payload):
        raise InvalidAdError("The amounts shown must match the approved amounts")


def _launch_arguments(campaign_id: str) -> dict[str, Any]:
    return {"object_id": campaign_id, "status": "ACTIVE"}


def validate_launch(payload: dict[str, Any]) -> None:
    """`details` is the full ad for a campaign built here, or None when resuming an existing one."""
    if set(payload) != {"campaign", "account", "budget_minor", "details", "texts", "arguments"}:
        raise InvalidAdError("Unexpected campaign fields")
    _check_campaign(payload["campaign"])
    _check_account(payload["account"])
    _check_budget(payload["budget_minor"])
    details = payload["details"]
    if details is not None:
        keys = {"goal", "category", "page", "audience", "schedule", "ad", "ad_set_id", "ad_id"}
        if not isinstance(details, dict) or set(details) != keys:
            raise InvalidAdError("Unexpected ad details")
        if details["goal"] not in GOALS or details["category"] not in SPECIAL_CATEGORIES:
            raise InvalidAdError("Unknown goal or category")
        check_audience(details["audience"], details["category"])
        check_ad(details["ad"])
        dates = details["schedule"]
        if not isinstance(dates, dict) or set(dates) != {"start", "end", "days"}:
            raise InvalidAdError("Start and end dates are required")
        start, end = parse_time(dates["start"]), parse_time(dates["end"])
        if start is None or end is None or schedule(start, dates["days"])["end"] != end.isoformat():
            raise InvalidAdError("The end date must match the number of days")
        if not all(_NUMERIC.match(str(details[key])) for key in ("ad_set_id", "ad_id")):
            raise InvalidAdError("A valid ad is required")
    _check_texts(payload)
    if payload["arguments"] != _launch_arguments(payload["campaign"]["id"]):
        raise InvalidAdError("The launch must match the approved campaign")


def build_launch_payload(
    *, campaign: dict[str, str], account: dict[str, Any], budget_minor: int,
    details: dict[str, Any] | None,
) -> dict[str, Any]:
    payload = {
        "campaign": campaign,
        "account": {key: account[key] for key in ("id", "name", "currency")},
        "budget_minor": budget_minor,
        "details": details,
        "arguments": _launch_arguments(campaign["id"]),
    }
    payload["texts"] = _texts(payload)
    validate_launch(payload)
    return payload


def _change_arguments(payload: dict[str, Any]) -> dict[str, Any]:
    arguments: dict[str, Any] = {"campaign_id": payload["campaign"]["id"]}
    if payload["change"] == "pause":
        return arguments | {"status": "PAUSED"}
    currency = payload["account"]["currency"]
    return arguments | {"daily_budget": from_minor(payload["budget_minor"], currency)}


def validate_change(payload: dict[str, Any]) -> None:
    keys = {"campaign", "account", "change", "old_budget_minor", "budget_minor", "texts",
            "arguments"}
    if set(payload) != keys:
        raise InvalidAdError("Unexpected campaign fields")
    _check_campaign(payload["campaign"])
    _check_account(payload["account"])
    if payload["change"] == "budget":
        _check_budget(payload["budget_minor"])
        _check_budget(payload["old_budget_minor"])
    elif payload["change"] != "pause" or payload["budget_minor"] is not None:
        raise InvalidAdError('The change must be "pause" or "budget"')
    _check_texts(payload)
    if payload["arguments"] != _change_arguments(payload):
        raise InvalidAdError("The change must match what was approved")


def build_change_payload(
    *, campaign: dict[str, str], account: dict[str, Any], change: str,
    old_budget_minor: int | None, budget_minor: int | None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "campaign": campaign,
        "account": {key: account[key] for key in ("id", "name", "currency")},
        "change": change,
        "old_budget_minor": old_budget_minor,
        "budget_minor": budget_minor,
    }
    payload["arguments"] = _change_arguments(payload)
    payload["texts"] = _texts(payload)
    validate_change(payload)
    return payload


def validate_delete(payload: dict[str, Any]) -> None:
    if set(payload) != {"campaign", "account", "arguments"}:
        raise InvalidAdError("Unexpected campaign fields")
    _check_campaign(payload["campaign"])
    _check_account(payload["account"])
    if payload["arguments"] != {"campaign_id": payload["campaign"]["id"]}:
        raise InvalidAdError("The delete must match the approved campaign")


def build_delete_payload(
    *, campaign: dict[str, str], account: dict[str, Any]
) -> dict[str, Any]:
    payload = {
        "campaign": campaign,
        "account": {key: account[key] for key in ("id", "name", "currency")},
        "arguments": {"campaign_id": campaign["id"]},
    }
    validate_delete(payload)
    return payload


def payload_arguments(payload: dict[str, Any]) -> dict[str, Any]:
    return dict(payload["arguments"])
