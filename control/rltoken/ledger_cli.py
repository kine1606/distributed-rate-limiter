"""Operate the local PostgreSQL test-credit ledger."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import sys

from .catalog import DEFAULT_CATALOG, Catalog
from .commerce import CheckoutError, Commerce
from .export import month_range, orders_csv, usage_csv
from .keys import WORKSPACE_ID
from .ledger import Ledger


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init")
    grant = sub.add_parser("grant")
    grant.add_argument("workspace")
    grant.add_argument("reference")
    grant.add_argument("credits", type=int)
    grant.add_argument("--daily-credits", type=int)
    daily = sub.add_parser("set-daily-limit")
    daily.add_argument("workspace")
    daily.add_argument("credits", type=int)
    sub.add_parser("recover")
    sub.add_parser("audit")
    sub.add_parser("pause")
    sub.add_parser("resume")
    budget = sub.add_parser("set-budget")
    budget.add_argument("usd_nanos", type=int)
    reconcile = sub.add_parser("reconcile-supplier")
    reconcile.add_argument("workspace")
    reconcile.add_argument("request_id")
    reconcile.add_argument("usd_nanos", type=int)
    catalog = sub.add_parser("publish-catalog")
    catalog.add_argument("path", nargs="?", type=Path, default=DEFAULT_CATALOG)
    capture = sub.add_parser("simulate-payment")
    capture.add_argument("order_id")
    capture.add_argument("status", choices=("pending", "paid", "failed", "disputed", "refunded"))
    sub.add_parser("replay-checkouts")
    sub.add_parser("audit-checkouts")
    sub.add_parser("pause-sales")
    sub.add_parser("resume-sales")
    sub.add_parser("enable-gifts")
    sub.add_parser("disable-gifts")
    revoke = sub.add_parser("revoke-gift-code")
    revoke.add_argument("order_id")
    limits = sub.add_parser("set-sales-limits")
    limits.add_argument("slots", type=int)
    limits.add_argument("per_workspace", type=int)
    start = sub.add_parser("start-bonus")
    start.add_argument("campaign")
    start.add_argument("--package", default="standard")
    start.add_argument("--credits", type=int, default=500_000)
    start.add_argument("--max-remaining", type=int, default=2_000_000)
    sub.add_parser("stop-bonus")
    bonus_report = sub.add_parser("bonus-report")
    bonus_report.add_argument("campaign")
    sub.add_parser("pilot-report")
    sub.add_parser("alerts")
    export = sub.add_parser("export")
    export.add_argument("records", choices=("usage", "orders"))
    export.add_argument("month", help="UTC month, such as 2026-12")
    args = parser.parse_args()
    dsn = os.environ.get("TOKEN_API_LEDGER_DSN")
    if not dsn:
        parser.error("set TOKEN_API_LEDGER_DSN")
    if hasattr(args, "workspace") and not WORKSPACE_ID.fullmatch(args.workspace):
        parser.error("invalid workspace")

    async def run():
        ledger = Ledger(dsn)
        if args.command in {"publish-catalog", "simulate-payment", "replay-checkouts", "audit-checkouts",
                            "pause-sales", "resume-sales", "enable-gifts", "disable-gifts", "revoke-gift-code",
                            "set-sales-limits", "start-bonus", "stop-bonus", "bonus-report", "pilot-report", "alerts"}:
            commerce = Commerce(ledger, os.environ.get("TOKEN_API_CHECKOUT_SECRET", ""))
        match args.command:
            case "init":
                await ledger.migrate()
            case "grant":
                daily = None if args.daily_credits is None else args.daily_credits * 10
                return {"granted": await ledger.grant(args.workspace, args.reference, args.credits * 10, daily)}
            case "recover":
                return {"processed": await ledger.recover()}
            case "set-daily-limit":
                return {"effective_utc_day": await ledger.set_daily_limit(args.workspace, args.credits * 10)}
            case "audit":
                return await ledger.audit()
            case "pause" | "resume":
                await ledger.configure_platform(paused=args.command == "pause")
            case "set-budget":
                await ledger.configure_platform(budget=args.usd_nanos)
            case "reconcile-supplier":
                return {"reconciled": await ledger.reconcile_supplier(args.workspace, args.request_id, args.usd_nanos)}
            case "publish-catalog":
                await commerce.publish(Catalog.load(args.path))
            case "simulate-payment":
                notice = await commerce.provider_transition(args.order_id, args.status)
                return await commerce.deliver(notice)
            case "replay-checkouts":
                return {"processed": await commerce.replay_pending()}
            case "audit-checkouts":
                return await commerce.audit()
            case "pause-sales" | "resume-sales":
                await commerce.set_sales_pause(args.command == "pause-sales")
            case "enable-gifts" | "disable-gifts":
                await commerce.set_gifts_enabled(args.command == "enable-gifts")
            case "revoke-gift-code":
                await commerce.rotate_gift_code(args.order_id)
            case "set-sales-limits":
                await commerce.set_sales_limits(args.slots, args.per_workspace)
            case "start-bonus":
                await commerce.start_bonus(args.campaign, args.package, args.credits, args.max_remaining)
            case "stop-bonus":
                await commerce.stop_bonus()
            case "bonus-report":
                return await commerce.bonus_report(args.campaign)
            case "pilot-report":
                return await commerce.pilot_report()
            case "alerts":
                return await commerce.alerts()
            case "export":
                first, end = month_range(args.month)
                lines = (orders_csv(ledger, first, end) if args.records == "orders"
                         else usage_csv(ledger.billing(first, end), operator=True))
                async for text in lines:
                    sys.stdout.write(text)
                return None
        return {"ok": True}

    try:
        result = asyncio.run(run())
    except (ValueError, CheckoutError) as error:
        parser.error(str(error))
    if result is None:
        return
    print(json.dumps(result, default=str))
    if result.get("ok") is False:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
