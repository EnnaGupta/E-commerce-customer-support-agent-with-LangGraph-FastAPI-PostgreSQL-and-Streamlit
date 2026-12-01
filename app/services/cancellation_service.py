from typing import Any, Dict

from sqlalchemy.orm import Session

from app.models import AuditLog, Order, OrderStatus


def cancel_order(
    db: Session, customer_id: int, order_number: str, actor: str
) -> Dict[str, Any]:
    """Cancel an order transactionally only if owned by customer_id and status is PROCESSING."""
    normalized = order_number.strip().upper()
    order = (
        db.query(Order)
        .filter(Order.customer_id == customer_id, Order.order_number == normalized)
        .first()
    )
    if order is None:
        return {
            "found": False,
            "cancelled": False,
            "order_number": normalized,
            "reason": f"Order {normalized} was not found for this customer.",
        }

    if order.status != OrderStatus.PROCESSING.value:
        return {
            "found": True,
            "cancelled": False,
            "order_number": order.order_number,
            "status": order.status,
            "reason": f"Orders with {order.status} status cannot be cancelled.",
        }

    order.status = OrderStatus.CANCELLED.value
    db.add(
        AuditLog(
            entity_type="ORDER",
            entity_id=order.order_number,
            action="ORDER_CANCELLED",
            actor=actor,
            details=f"customer_id={customer_id}",
        )
    )
    db.commit()
    db.refresh(order)

    return {
        "found": True,
        "cancelled": True,
        "order_number": order.order_number,
        "status": order.status,
        "reason": f"Order {order.order_number} has been cancelled.",
    }
