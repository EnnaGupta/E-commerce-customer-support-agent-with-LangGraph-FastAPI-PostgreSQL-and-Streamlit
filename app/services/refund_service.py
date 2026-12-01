from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Dict, Optional
from uuid import uuid4

from sqlalchemy.orm import Session

from app.models import AuditLog, Order, OrderStatus, Refund, RefundStatus, has_processed_refund

RETURN_WINDOW_DAYS = 7


def _record_audit(
    db: Session, entity_type: str, entity_id: str, action: str, actor: str, details: str = ""
) -> None:
    db.add(
        AuditLog(
            entity_type=entity_type,
            entity_id=entity_id,
            action=action,
            actor=actor,
            details=details,
        )
    )


def check_refund_eligibility(
    db: Session, customer_id: int, order_number: str, reason: str = ""
) -> Dict[str, Any]:
    """Deterministically evaluate refund eligibility from DB records and policy."""
    normalized = order_number.strip().upper()
    order = (
        db.query(Order)
        .filter(Order.customer_id == customer_id, Order.order_number == normalized)
        .first()
    )
    if order is None:
        return {
            "eligible": False,
            "order_number": normalized,
            "reason": f"Order {normalized} was not found for this customer.",
        }

    if order.status != OrderStatus.DELIVERED.value:
        return {
            "eligible": False,
            "order_id": order.id,
            "order_number": order.order_number,
            "amount": str(order.amount),
            "reason": (
                f"Order {order.order_number} has status {order.status}. "
                "Only DELIVERED orders are eligible for a return/refund."
            ),
        }

    if order.delivery_date is None:
        return {
            "eligible": False,
            "order_id": order.id,
            "order_number": order.order_number,
            "amount": str(order.amount),
            "reason": "Delivery date is missing; manual verification is required.",
        }

    days_since_delivery = (date.today() - order.delivery_date).days
    if days_since_delivery > RETURN_WINDOW_DAYS:
        return {
            "eligible": False,
            "order_id": order.id,
            "order_number": order.order_number,
            "amount": str(order.amount),
            "reason": (
                f"Return window expired ({days_since_delivery} days since delivery; "
                f"limit is {RETURN_WINDOW_DAYS} calendar days)."
            ),
        }

    if has_processed_refund(db, order.id):
        return {
            "eligible": False,
            "order_id": order.id,
            "order_number": order.order_number,
            "amount": str(order.amount),
            "reason": "A successful (PROCESSED) refund already exists for this order.",
        }

    active_refund = (
        db.query(Refund)
        .filter(
            Refund.order_id == order.id,
            Refund.status.in_(
                [
                    RefundStatus.PENDING.value,
                    RefundStatus.PENDING_APPROVAL.value,
                    RefundStatus.APPROVED.value,
                    RefundStatus.PROCESSING.value,
                ]
            ),
        )
        .first()
    )
    if active_refund is not None:
        return {
            "eligible": False,
            "order_id": order.id,
            "order_number": order.order_number,
            "amount": str(order.amount),
            "existing_refund_id": active_refund.id,
            "reason": (
                f"An active refund request (#{active_refund.id}, status {active_refund.status}) "
                "already exists for this order."
            ),
        }

    return {
        "eligible": True,
        "order_id": order.id,
        "order_number": order.order_number,
        "amount": str(Decimal(order.amount)),
        "reason": f"Within {RETURN_WINDOW_DAYS}-day return window.",
        "requested_reason": reason or "Customer requested refund",
    }


def create_refund_request(
    db: Session,
    customer_id: int,
    order_number: str,
    reason: str,
    idempotency_key: Optional[str] = None,
) -> Refund:
    """Create a PENDING_APPROVAL refund request after deterministic validation."""
    cleaned_reason = (reason or "").strip()
    if cleaned_reason.lower() in {"", "null", "none", "n/a", "na", "nil", "unknown"}:
        raise ValueError("A valid return/refund reason is required.")

    if idempotency_key:
        existing_by_key = (
            db.query(Refund).filter(Refund.idempotency_key == idempotency_key).first()
        )
        if existing_by_key is not None:
            return existing_by_key

    eligibility = check_refund_eligibility(db, customer_id, order_number, cleaned_reason)
    if not eligibility["eligible"]:
        raise ValueError(eligibility["reason"])

    refund = Refund(
        order_id=eligibility["order_id"],
        customer_id=customer_id,
        reason=cleaned_reason,
        amount=Decimal(eligibility["amount"]),
        status=RefundStatus.PENDING_APPROVAL.value,
        idempotency_key=idempotency_key or uuid4().hex,
    )
    db.add(refund)
    db.flush()

    _record_audit(
        db,
        entity_type="REFUND",
        entity_id=str(refund.id),
        action="REFUND_REQUESTED",
        actor=f"customer:{customer_id}",
        details=f"order={eligibility['order_number']}, amount={eligibility['amount']}",
    )
    db.commit()
    db.refresh(refund)
    return refund


def approve_refund(
    db: Session, refund_id: int, approver: str, note: Optional[str] = None
) -> Refund:
    """Mark a pending refund request as APPROVED by an authorized admin."""
    refund = db.query(Refund).filter(Refund.id == refund_id).first()
    if refund is None:
        raise LookupError(f"Refund #{refund_id} not found.")

    if refund.status not in (RefundStatus.PENDING_APPROVAL.value, RefundStatus.PENDING.value):
        raise ValueError(
            f"Refund #{refund_id} cannot be approved from status {refund.status}."
        )

    refund.status = RefundStatus.APPROVED.value
    refund.approved_by = approver
    refund.approved_at = datetime.now(timezone.utc)
    _record_audit(
        db,
        entity_type="REFUND",
        entity_id=str(refund.id),
        action="REFUND_APPROVED",
        actor=approver,
        details=note or "",
    )
    db.commit()
    db.refresh(refund)
    return refund


def reject_refund(
    db: Session, refund_id: int, approver: str, note: Optional[str] = None
) -> Refund:
    """Mark a pending refund request as REJECTED by an authorized admin."""
    refund = db.query(Refund).filter(Refund.id == refund_id).first()
    if refund is None:
        raise LookupError(f"Refund #{refund_id} not found.")

    if refund.status not in (RefundStatus.PENDING_APPROVAL.value, RefundStatus.PENDING.value):
        raise ValueError(
            f"Refund #{refund_id} cannot be rejected from status {refund.status}."
        )

    refund.status = RefundStatus.REJECTED.value
    refund.approved_by = approver
    refund.approved_at = datetime.now(timezone.utc)
    refund.error_reason = note or "Rejected by administrator."
    _record_audit(
        db,
        entity_type="REFUND",
        entity_id=str(refund.id),
        action="REFUND_REJECTED",
        actor=approver,
        details=refund.error_reason,
    )
    db.commit()
    db.refresh(refund)
    return refund
