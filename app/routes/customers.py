from typing import List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth import get_current_customer
from app.database import get_db
from app.models import Customer, Order
from app.schemas import CustomerResponse, OrderResponse

router = APIRouter(prefix="/customers", tags=["Customers"])


@router.get("", response_model=List[CustomerResponse], status_code=status.HTTP_200_OK)
def get_customers(db: Session = Depends(get_db)):
    """Return all customers ordered by ID."""
    return db.query(Customer).order_by(Customer.id).all()


@router.get("/me/orders", response_model=List[OrderResponse], status_code=status.HTTP_200_OK)
def get_my_orders(
    customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
):
    """Return all orders belonging to the authenticated customer."""
    return (
        db.query(Order)
        .filter(Order.customer_id == customer.id)
        .order_by(Order.order_number)
        .all()
    )


@router.get("/{customer_id}", response_model=CustomerResponse, status_code=status.HTTP_200_OK)
def get_customer(customer_id: int, db: Session = Depends(get_db)):
    """Return a single customer by ID or raise 404."""
    customer = db.query(Customer).filter(Customer.id == customer_id).first()
    if customer is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Customer with id {customer_id} not found.",
        )
    return customer


@router.get(
    "/{customer_id}/orders",
    response_model=List[OrderResponse],
    status_code=status.HTTP_200_OK,
)
def get_customer_orders(customer_id: int, db: Session = Depends(get_db)):
    """Return all orders for a customer, or raise 404 if customer does not exist."""
    customer = db.query(Customer).filter(Customer.id == customer_id).first()
    if customer is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Customer with id {customer_id} not found.",
        )
    return (
        db.query(Order)
        .filter(Order.customer_id == customer_id)
        .order_by(Order.order_number)
        .all()
    )
