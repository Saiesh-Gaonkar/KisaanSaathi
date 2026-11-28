"""
rate_limit.py — Firestore-backed Distributed Sliding-Window & Daily Quota Limiter (Phase 2.5C).

Stores rate-limit state in `rate_limits/{bucket_key}` with explicit `expires_at` TTL
verification on read and atomic transaction updates across Cloud Run instances.
Never trusts uncollected TTL documents — always evaluates timestamps and `expires_at` explicitly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from fastapi import HTTPException

from app.firebase_client import get_firestore_client
from app.transactions import run_in_transaction, to_utc_datetime, utc_now


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    bucket_key: str
    count: int
    limit: int
    remaining: int
    reset_at: str
    window_seconds: int


def sanitize_bucket_key(bucket_prefix: str, subject_id: str, window_seconds: int) -> str:
    raw = f"{bucket_prefix}:{subject_id}:{window_seconds}s"
    return re.sub(r"[^a-zA-Z0-9._:-]+", "_", raw)[:180]


def enforce_rate_limit(
    bucket_prefix: str,
    subject_id: str,
    limit: int,
    window_seconds: int = 60,
    *,
    db: Any | None = None,
    now: datetime | None = None,
    raise_on_exceeded: bool = True,
) -> RateLimitResult:
    """
    Atomically evaluate and record one request against `rate_limits/{bucket_key}`.

    Uses a sliding window of epoch timestamps (or bounded window counter for daily quotas)
    with explicit `expires_at > now` enforcement regardless of Firestore TTL deletion lag.
    """
    if limit <= 0:
        raise ValueError("limit must be positive")
    if window_seconds <= 0:
        raise ValueError("window_seconds must be positive")

    client = db if db is not None else get_firestore_client()
    current = now or utc_now()
    now_epoch = current.timestamp()
    cutoff_epoch = now_epoch - float(window_seconds)
    bucket_key = sanitize_bucket_key(bucket_prefix, subject_id, window_seconds)
    doc_ref = client.collection("rate_limits").document(bucket_key)

    def _txn_step(txn: Any) -> RateLimitResult:
        snap = doc_ref.get(transaction=txn)
        data = (snap.to_dict() or {}) if snap.exists else {}
        doc_expires = to_utc_datetime(data.get("expires_at"))

        if not snap.exists or (doc_expires is not None and doc_expires <= current):
            active_timestamps: list[float] = []
            counter_count = 0
        else:
            raw_ts = data.get("timestamps") or []
            active_timestamps = [
                float(ts) for ts in raw_ts if isinstance(ts, (int, float)) and float(ts) > cutoff_epoch
            ]
            counter_count = int(data.get("count") or len(active_timestamps))

        use_counter_only = limit > 500
        current_count = counter_count if use_counter_only else len(active_timestamps)
        if current_count >= limit:
            oldest = min(active_timestamps) if active_timestamps else now_epoch
            reset_dt = datetime.fromtimestamp(oldest + window_seconds, tz=current.tzinfo)
            return RateLimitResult(
                allowed=False,
                bucket_key=bucket_key,
                count=current_count,
                limit=limit,
                remaining=0,
                reset_at=reset_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                window_seconds=window_seconds,
            )

        updated_timestamps = [] if use_counter_only else (active_timestamps + [now_epoch])
        new_count = (counter_count + 1) if use_counter_only else len(updated_timestamps)
        expires_at = current + timedelta(seconds=window_seconds + 60)
        anchor_ts = min(updated_timestamps) if updated_timestamps else now_epoch
        reset_dt = datetime.fromtimestamp(anchor_ts + window_seconds, tz=current.tzinfo)

        txn.set(
            doc_ref,
            {
                "bucket_key": bucket_key,
                "bucket_prefix": bucket_prefix,
                "subject_id": subject_id,
                "window_seconds": window_seconds,
                "limit": limit,
                "count": new_count,
                "timestamps": updated_timestamps,
                "updated_at": current,
                "expires_at": expires_at,
            },
        )
        return RateLimitResult(
            allowed=True,
            bucket_key=bucket_key,
            count=new_count,
            limit=limit,
            remaining=max(0, limit - new_count),
            reset_at=reset_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
            window_seconds=window_seconds,
        )

    result = run_in_transaction(client, _txn_step)
    if not result.allowed and raise_on_exceeded:
        raise HTTPException(
            status_code=429,
            detail=f"Rate limit exceeded for '{bucket_prefix}' ({limit}/{window_seconds}s). Retry after {result.reset_at}.",
            headers={"Retry-After": str(min(window_seconds, 60))},
        )
    return result


def check_daily_quota(
    bucket_prefix: str,
    subject_id: str,
    daily_limit: int,
    *,
    db: Any | None = None,
    now: datetime | None = None,
    raise_on_exceeded: bool = True,
) -> RateLimitResult:
    """Enforce a rolling 24-hour (86,400s) quota via Firestore rate_limits."""
    return enforce_rate_limit(
        bucket_prefix=bucket_prefix,
        subject_id=subject_id,
        limit=daily_limit,
        window_seconds=86_400,
        db=db,
        now=now,
        raise_on_exceeded=raise_on_exceeded,
    )
