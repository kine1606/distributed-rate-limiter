"""CSV billing records for one UTC month."""

import csv
from datetime import UTC, date, timedelta
from io import StringIO
import re

from .credits import format_credits


USAGE = ("request_id", "created_at", "billing_day", "state", "model", "tariff_id", "input_tokens",
         "cached_input_tokens", "output_tokens", "credits_charged")
ORDERS = ("id", "workspace", "created_at", "package_id", "version", "checkout_type", "credits", "bonus_credits",
          "amount_minor", "currency", "state", "claimed_by")


def month_range(value: str) -> tuple[date, date]:
    if not re.fullmatch(r"20\d\d-\d\d", value):
        raise ValueError("month must look like 2026-12")
    first = date.fromisoformat(value + "-01")
    return first, (first + timedelta(days=31)).replace(day=1)


def line(values) -> str:
    text = StringIO()
    csv.writer(text).writerow(values)
    return text.getvalue()


def utc(moment) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


async def usage_csv(rows, *, operator=False):
    yield line(USAGE + (("workspace", "supplier_spent_usd_nanos") if operator else ()))
    async for row in rows:
        body = row["response"] or {}
        usage = body.get("usage", {})
        values = [row["id"], utc(row["created_at"]), row["day"], row["state"], row["model"], row["tariff_id"],
                  usage.get("input_tokens"), usage.get("cached_input_tokens"), usage.get("output_tokens"),
                  body.get("credits_charged", format_credits(0))]
        yield line(values + ([row["workspace"], row["supplier_spent_nanos"]] if operator else []))


async def orders_csv(ledger, first, end):
    yield line(ORDERS)
    async with ledger.transaction() as db:
        await db.execute(f"""
            SELECT {', '.join(ORDERS)} FROM token_orders
            WHERE created_at AT TIME ZONE 'UTC' >= %s AND created_at AT TIME ZONE 'UTC' < %s ORDER BY created_at, id
        """, (first, end))
        rows = await db.fetchall()
    for row in rows:
        yield line([utc(row[key]) if key == "created_at" else row[key] for key in ORDERS])
