"""Usage-credit ledger for the client-facing product.

Pricing model:
  - USD $5.00, GST-inclusive where GST applies
  - 500 credits per pack for cover-letter/application and setup AI tasks
  - No monthly reset and no daily application cap

Credits are reserved before each billable LLM task. Cover letters,
resume_focus, and keywords are priced by the server-side AI quality setting:
Pro costs 1 credit and Standard costs 0.5 credits. Fit costs 0.5 credits per
assessed Quick Apply role. If the LLM task fails, the proxy refunds the
reserved amount. Form-answering costs 0.05 credits per paid form-answer LLM
call.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from fastapi import HTTPException

from .state_db import import_legacy_credits, private_id, read_conn, transaction

PACK_PRICE_USD = 5.00
CREDITS_PER_PACK = 500
PRICE_INCLUDES_GST = True
FIT_CREDIT_COST = 0.5
FORM_CREDIT_COST = 0.05
CLASSIFY_CREDIT_COST = 0.025

STATE_DIR = Path(os.environ.get("SEEKBOT_SERVER_STATE_DIR", ".seekbot_server_state"))
CREDITS_STATE_FILE = STATE_DIR / "credits.json"


def _blank_account() -> dict:
    return {
        "credits_remaining": 0,
        "credits_purchased": 0,
        "credits_used": 0,
        "packs_purchased": 0,
        "last_purchase_at": 0.0,
        "last_used_at": 0.0,
    }


def _credit_amount(value) -> float | int:
    amount = float(value or 0)
    if amount.is_integer():
        return int(amount)
    return round(amount, 2)


def _row_to_account(row) -> dict:
    if row is None:
        return _blank_account()
    return {
        "credits_remaining": _credit_amount(row["credits_remaining"]),
        "credits_purchased": _credit_amount(row["credits_purchased"]),
        "credits_used": _credit_amount(row["credits_used"]),
        "packs_purchased": int(row["packs_purchased"]),
        "last_purchase_at": float(row["last_purchase_at"]),
        "last_used_at": float(row["last_used_at"]),
    }


def _ensure_account(conn, licence_key: str) -> None:
    ledger_key = private_id(licence_key, "licence")
    conn.execute(
        """
        INSERT OR IGNORE INTO credits (
            licence_key, credits_remaining, credits_purchased, credits_used,
            packs_purchased, last_purchase_at, last_used_at, updated_at
        )
        VALUES (?, 0, 0, 0, 0, 0, 0, ?)
        """,
        (ledger_key, time.time()),
    )


def grant_pack(licence_key: str, *, packs: int = 1, payment_ref: str = "") -> dict:
    """Grant one or more USD $5 / 500-credit packs to a licence key."""
    if not licence_key:
        raise ValueError("Missing licence key")
    if packs < 1:
        raise ValueError("packs must be >= 1")

    now = time.time()
    ledger_key = private_id(licence_key, "licence")
    credits = CREDITS_PER_PACK * packs
    with transaction() as conn:
        _ensure_account(conn, licence_key)
        if payment_ref:
            payment_ref_key = private_id(payment_ref, "payment_ref")
            existing = conn.execute(
                """
                SELECT 1 FROM payment_refs
                WHERE licence_key = ? AND payment_ref = ?
                """,
                (ledger_key, payment_ref_key),
            ).fetchone()
            if existing:
                return _status_in_conn(conn, licence_key)
            conn.execute(
                """
                INSERT INTO payment_refs (licence_key, payment_ref, created_at)
                VALUES (?, ?, ?)
                """,
                (ledger_key, payment_ref_key, now),
            )
        conn.execute(
            """
            UPDATE credits
            SET credits_remaining = credits_remaining + ?,
                credits_purchased = credits_purchased + ?,
                packs_purchased = packs_purchased + ?,
                last_purchase_at = ?,
                updated_at = ?
            WHERE licence_key = ?
            """,
            (credits, credits, packs, now, now, ledger_key),
        )
        return _status_in_conn(conn, licence_key)
    return status(licence_key)


def ensure_dev_pack(licence_key: str, *, enabled: bool = False) -> None:
    """Optionally grant a first pack in local/dev mode only."""
    if not enabled:
        return
    if status(licence_key)["credits_purchased"] == 0:
        grant_pack(licence_key, payment_ref="dev_auto_grant")


def require_credit(licence_key: str) -> None:
    remaining = status(licence_key)["credits_remaining"]
    if remaining <= 0:
        raise HTTPException(
            status_code=402,
            detail=(
                f"No RoleRunner credits remaining. Buy another "
                f"{CREDITS_PER_PACK}-credit pack for ${PACK_PRICE_USD:.2f} USD."
            ),
        )


def require_credit_or_recent_use(
    licence_key: str,
    *,
    grace_seconds: int = 900,
) -> None:
    """
    Gate helper tasks without breaking the last-credit application flow.

    Billable LLM tasks consume credits. The same application may still need
    follow-up form-answer calls immediately after a credit is spent, so helper
    tasks are allowed for a short window after the most recent credit use.
    """
    account = status(licence_key)
    if account["credits_remaining"] > 0:
        return
    last_used_at = float(account.get("last_used_at", 0.0) or 0.0)
    if last_used_at and time.time() - last_used_at <= grace_seconds:
        return
    require_credit(licence_key)


def consume_credit(licence_key: str, *, amount: float = 1.0) -> dict:
    amount = float(amount)
    if amount <= 0:
        raise ValueError("credit amount must be positive")
    now = time.time()
    ledger_key = private_id(licence_key, "licence")
    with transaction() as conn:
        _ensure_account(conn, licence_key)
        remaining = conn.execute(
            "SELECT credits_remaining FROM credits WHERE licence_key = ?",
            (ledger_key,),
        ).fetchone()["credits_remaining"]
        if float(remaining) < amount:
            raise HTTPException(
                status_code=402,
                detail=(
                    f"No RoleRunner credits remaining. Buy another "
                    f"{CREDITS_PER_PACK}-credit pack for ${PACK_PRICE_USD:.2f} USD."
                ),
            )
        conn.execute(
            """
            UPDATE credits
            SET credits_remaining = credits_remaining - ?,
                credits_used = credits_used + ?,
                last_used_at = ?,
                updated_at = ?
            WHERE licence_key = ?
            """,
            (amount, amount, now, now, ledger_key),
        )
        return _status_in_conn(conn, licence_key)


def refund_credit(licence_key: str, *, amount: float = 1.0) -> dict:
    """Return previously consumed credits after a failed billable LLM task."""
    amount = float(amount)
    if amount <= 0:
        raise ValueError("credit amount must be positive")
    now = time.time()
    ledger_key = private_id(licence_key, "licence")
    with transaction() as conn:
        _ensure_account(conn, licence_key)
        conn.execute(
            """
            UPDATE credits
            SET credits_remaining = credits_remaining + ?,
                credits_used = CASE
                    WHEN credits_used >= ? THEN credits_used - ?
                    ELSE 0
                END,
                updated_at = ?
            WHERE licence_key = ?
            """,
            (amount, amount, amount, now, ledger_key),
        )
        return _status_in_conn(conn, licence_key)


def _status_in_conn(conn, licence_key: str) -> dict:
    ledger_key = private_id(licence_key, "licence")
    row = conn.execute(
        """
        SELECT credits_remaining, credits_purchased, credits_used,
               packs_purchased, last_purchase_at, last_used_at
        FROM credits
        WHERE licence_key = ?
        """,
        (ledger_key,),
    ).fetchone()
    account = _row_to_account(row)
    return {
        "price_usd": PACK_PRICE_USD,
        "price_includes_gst": PRICE_INCLUDES_GST,
        "credits_per_pack": CREDITS_PER_PACK,
        **account,
    }


def status(licence_key: str) -> dict:
    ledger_key = private_id(licence_key, "licence")
    with read_conn() as conn:
        row = conn.execute(
            """
            SELECT credits_remaining, credits_purchased, credits_used,
                   packs_purchased, last_purchase_at, last_used_at
            FROM credits
            WHERE licence_key = ?
            """,
            (ledger_key,),
        ).fetchone()
    account = _row_to_account(row)
    return {
        "price_usd": PACK_PRICE_USD,
        "price_includes_gst": PRICE_INCLUDES_GST,
        "credits_per_pack": CREDITS_PER_PACK,
        **account,
    }


import_legacy_credits(CREDITS_STATE_FILE)
