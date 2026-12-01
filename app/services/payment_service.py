from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy.orm import Session

from app.models import AuditLog, Order, Refund, RefundStatus, has_processed_refund


def process_approved_refund(
    db: Session,
    refund_id: int,
    idempotency_key: Optional[str] = None,
    simulate_failure: bool = False,
) -> Refund:
    """Simulate payment processing for an APPROVED refund with idempotency protection."""
    refund = db.query(Refund).filter(Refund.id == refund_id).first()
    if refund is None:
        raise LookupError(f"Refund #{refund_id} not found.")

    if refund.status == RefundStatus.PROCESSED.value:
        return refund

    if idempotency_key and refund.idempotency_key and refund.idempotency_key != idempotency_key:
        raise ValueError("Idempotency key mismatch for refund processing.")

    if refund.status != RefundStatus.APPROVED.value:
        raise ValueError(
            f"Refund #{refund_id} must be APPROVED before processing (current: {refund.status})."
        )

    order = db.query(Order).filter(Order.id == refund.order_id).first()
    if order is None:
        raise LookupError(f"Order #{refund.order_id} not found.")

    if Decimal(refund.amount) <= Decimal("0") or Decimal(refund.amount) > Decimal(order.amount):
        raise ValueError("Refund amount is invalid or exceeds paid order amount.")

    if has_processed_refund(db, order.id):
        raise ValueError("Order already has a PROCESSED refund.")

    refund.status = RefundStatus.PROCESSING.value
    db.flush()

    if simulate_failure:
        refund.status = RefundStatus.FAILED.value
        refund.error_reason = "Simulated payment gateway failure."
        db.add(
            AuditLog(
                entity_type="REFUND",
                entity_id=str(refund.id),
                action="REFUND_FAILED",
                actor="payment_simulator",
                details=refund.error_reason,
            )
        )
        db.commit()
        db.refresh(refund)
        return refund

    refund.status = RefundStatus.PROCESSED.value
    refund.processed_at = datetime.now(timezone.utc)
    refund.error_reason = None
    db.add(
        AuditLog(
            entity_type="REFUND",
            entity_id=str(refund.id),
            action="REFUND_PROCESSED",
            actor="payment_simulator",
            details=f"amount={refund.amount}",
        )
    )
    db.commit()
    db.refresh(refund)
    return refund
