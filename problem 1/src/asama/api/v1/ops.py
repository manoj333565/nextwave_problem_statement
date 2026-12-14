"""Operational health, readiness, and DLQ replay endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from asama.api.deps import require_admin
from asama.db.models import NotificationDelivery, OutboxEvent
from asama.db.models.company import utcnow
from asama.db.session import get_db_session
from asama.schemas.notification import DLQReplayRequest, DLQReplayResponse
from asama.workers.webhook_worker import NOTIFY_STREAM

router = APIRouter(tags=["ops"])


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness probe."""
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(db: AsyncSession = Depends(get_db_session)) -> dict[str, str]:
    """Readiness probe verifying database connectivity."""
    try:
        await db.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "DB_UNAVAILABLE", "message": "Database unavailable"},
        ) from exc
    return {"status": "ready"}


@router.post("/v1/ops/dlq/replay", response_model=DLQReplayResponse)
async def replay_dlq_deliveries(
    body: DLQReplayRequest,
    _: None = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
) -> DLQReplayResponse:
    """Re-queue selected dead-lettered notifications back to delivery workers via outbox."""
    requeued_ids: list[uuid.UUID] = []
    now = utcnow()

    for delivery_id in body.delivery_ids:
        delivery = await db.get(NotificationDelivery, delivery_id)
        if delivery is None or delivery.delivery_status != "dead_lettered":
            continue
        delivery.delivery_status = "queued"
        delivery.attempt_count = 0
        delivery.last_error = None
        delivery.next_retry_at = None
        db.add(
            OutboxEvent(
                aggregate_type="notification",
                aggregate_id=delivery.id,
                event_type="notification.replayed",
                stream_name=NOTIFY_STREAM,
                payload={
                    "delivery_id": str(delivery.id),
                    "post_id": str(delivery.post_id),
                    "replayed_at": now.isoformat(),
                },
            )
        )
        requeued_ids.append(delivery.id)

    await db.commit()
    return DLQReplayResponse(requeued_count=len(requeued_ids), delivery_ids=requeued_ids)
