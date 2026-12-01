import re
from typing import Any, Dict, List

from langchain_core.tools import tool
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import Order, OrderStatus
from app.services.cancellation_service import cancel_order
from app.services.refund_service import check_refund_eligibility


class GetCustomerOrdersInput(BaseModel):
    customer_id: int = Field(description="Trusted ID of the authenticated customer.")


class GetOrderDetailsInput(BaseModel):
    customer_id: int = Field(description="Trusted ID of the authenticated customer.")
    order_number: str = Field(description="Order number to look up (e.g. ORD102).")


class CheckCancellationInput(BaseModel):
    order_status: str = Field(
        description="Current status of the order (PROCESSING, SHIPPED, DELIVERED, CANCELLED)."
    )


class CheckRefundEligibilityInput(BaseModel):
    customer_id: int = Field(description="Trusted ID of the authenticated customer.")
    order_number: str = Field(description="Order number to check refund eligibility for.")
    reason: str = Field(default="", description="Reason for refund request.")


def _serialize_order(order: Order) -> Dict[str, Any]:
    return {
        "order_number": order.order_number,
        "product_name": order.product_name,
        "amount": str(order.amount),
        "status": order.status,
        "order_date": order.order_date.isoformat() if order.order_date else None,
        "delivery_date": order.delivery_date.isoformat() if order.delivery_date else None,
    }


def fetch_customer_orders(db: Session, customer_id: int) -> List[Dict[str, Any]]:
    """Fetch all orders belonging to the given customer_id."""
    orders = (
        db.query(Order)
        .filter(Order.customer_id == customer_id)
        .order_by(Order.order_number)
        .all()
    )
    return [_serialize_order(order) for order in orders]


def _normalize_order_number(order_number: str) -> str:
    cleaned = re.sub(r"\s+", "", order_number.strip().upper())
    match = re.fullmatch(r"ORDER(\d+)", cleaned)
    if match:
        return f"ORD{match.group(1)}"
    return cleaned


def fetch_order_details(db: Session, customer_id: int, order_number: str) -> Dict[str, Any]:
    """Fetch a single order only if it belongs to the given customer_id."""
    normalized = _normalize_order_number(order_number)
    order = (
        db.query(Order)
        .filter(
            Order.customer_id == customer_id,
            Order.order_number == normalized,
        )
        .first()
    )
    if order is None:
        return {
            "found": False,
            "order_number": normalized,
            "message": f"Order {normalized} was not found for this customer.",
        }

    data = _serialize_order(order)
    data["found"] = True
    return data


def evaluate_cancellation_eligibility(order_status: str) -> Dict[str, Any]:
    """Check whether an order status is eligible for cancellation without mutating state."""
    normalized_status = order_status.strip().upper()
    if normalized_status == OrderStatus.PROCESSING.value:
        return {
            "eligible": True,
            "status": normalized_status,
            "reason": "Orders with PROCESSING status are eligible for cancellation under our policy.",
        }
    if normalized_status == OrderStatus.SHIPPED.value:
        return {
            "eligible": False,
            "status": normalized_status,
            "reason": "Orders with SHIPPED status cannot be cancelled.",
        }
    if normalized_status == OrderStatus.DELIVERED.value:
        return {
            "eligible": False,
            "status": normalized_status,
            "reason": "Orders with DELIVERED status cannot be cancelled.",
        }
    if normalized_status == OrderStatus.CANCELLED.value:
        return {
            "eligible": False,
            "status": normalized_status,
            "reason": "This order is already CANCELLED.",
        }
    return {
        "eligible": False,
        "status": normalized_status,
        "reason": f"Order status '{normalized_status}' is not eligible for cancellation.",
    }


@tool("get_customer_orders", args_schema=GetCustomerOrdersInput)
def get_customer_orders_tool(customer_id: int) -> List[Dict[str, Any]]:
    """Fetch all orders belonging to the trusted customer_id."""
    db = SessionLocal()
    try:
        return fetch_customer_orders(db, customer_id)
    finally:
        db.close()


@tool("get_order_details", args_schema=GetOrderDetailsInput)
def get_order_details_tool(customer_id: int, order_number: str) -> Dict[str, Any]:
    """Fetch details for a specific order only if it belongs to customer_id."""
    db = SessionLocal()
    try:
        return fetch_order_details(db, customer_id, order_number)
    finally:
        db.close()


@tool("check_cancellation_eligibility", args_schema=CheckCancellationInput)
def check_cancellation_eligibility_tool(order_status: str) -> Dict[str, Any]:
    """Check if an order with the given status is eligible for cancellation (read-only)."""
    return evaluate_cancellation_eligibility(order_status)


@tool("check_refund_eligibility", args_schema=CheckRefundEligibilityInput)
def check_refund_eligibility_tool(
    customer_id: int, order_number: str, reason: str = ""
) -> Dict[str, Any]:
    """Deterministically check refund eligibility for a customer's order."""
    db = SessionLocal()
    try:
        return check_refund_eligibility(db, customer_id, order_number, reason)
    finally:
        db.close()


def execute_order_cancellation(customer_id: int, order_number: str) -> Dict[str, Any]:
    """Execute transactional order cancellation for an eligible PROCESSING order."""
    db = SessionLocal()
    try:
        return cancel_order(db, customer_id, order_number, actor=f"customer:{customer_id}")
    finally:
        db.close()
