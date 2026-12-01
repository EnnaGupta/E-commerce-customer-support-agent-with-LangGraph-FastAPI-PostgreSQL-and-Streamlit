from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session, joinedload

from app.auth import get_optional_customer_id
from app.database import get_db
from app.models import Order
from app.schemas import OrderDetailResponse

router = APIRouter(prefix="/orders", tags=["Orders"])


@router.get("/{order_number}", response_model=OrderDetailResponse, status_code=status.HTTP_200_OK)
def get_order(
    order_number: str,
    customer_id: Optional[int] = Depends(get_optional_customer_id),
    db: Session = Depends(get_db),
):
    """Return an order with customer details; enforce ownership when X-Customer-Id is sent."""
    order = (
        db.query(Order)
        .options(joinedload(Order.customer))
        .filter(Order.order_number == order_number.strip().upper())
        .first()
    )
    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Order '{order_number}' not found.",
        )
    if customer_id is not None and order.customer_id != customer_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: order belongs to another customer.",
        )
    return order
