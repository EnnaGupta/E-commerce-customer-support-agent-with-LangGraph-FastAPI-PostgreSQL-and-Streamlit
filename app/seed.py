from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.auth import hash_password
from app.database import Base, SessionLocal, engine
from app.models import (
    Customer,
    Order,
    OrderStatus,
    Refund,
    RefundStatus,
    User,
    UserRole,
    has_processed_refund,
)


def seed_customers(db: Session) -> dict:
    """Insert mock customers idempotently and return a map by email."""
    customers_data = [
        {"id": 1, "name": "Rahul Sharma", "email": "rahul@gmail.com", "phone": "9876543210"},
        {"id": 2, "name": "Priya Verma", "email": "priya@gmail.com", "phone": "9876543211"},
        {"id": 3, "name": "Aman Gupta", "email": "aman@gmail.com", "phone": "9876543212"},
        {"id": 4, "name": "Neha Kapoor", "email": "neha@gmail.com", "phone": "9876543213"},
    ]

    customer_by_email = {}
    for item in customers_data:
        existing = (
            db.query(Customer)
            .filter((Customer.id == item["id"]) | (Customer.email == item["email"]))
            .first()
        )
        if existing is None:
            existing = Customer(**item)
            db.add(existing)
            db.flush()
        customer_by_email[existing.email] = existing

    db.execute(
        text(
            "SELECT setval(pg_get_serial_sequence('customers', 'id'), "
            "COALESCE((SELECT MAX(id) FROM customers), 1))"
        )
    )
    return customer_by_email


def seed_orders(db: Session, customer_by_email: dict) -> dict:
    """Insert mock orders idempotently and return a map by order_number."""
    today = date.today()
    orders_data = [
        {
            "order_number": "ORD101",
            "customer_email": "rahul@gmail.com",
            "product_name": "Laptop",
            "amount": Decimal("55000.00"),
            "status": OrderStatus.DELIVERED.value,
            "order_date": today - timedelta(days=10),
            "delivery_date": today - timedelta(days=5),
        },
        {
            "order_number": "ORD102",
            "customer_email": "rahul@gmail.com",
            "product_name": "Headphones",
            "amount": Decimal("2000.00"),
            "status": OrderStatus.SHIPPED.value,
            "order_date": today - timedelta(days=3),
            "delivery_date": None,
        },
        {
            "order_number": "ORD103",
            "customer_email": "priya@gmail.com",
            "product_name": "Keyboard",
            "amount": Decimal("3000.00"),
            "status": OrderStatus.PROCESSING.value,
            "order_date": today - timedelta(days=1),
            "delivery_date": None,
        },
        {
            "order_number": "ORD104",
            "customer_email": "aman@gmail.com",
            "product_name": "Mouse",
            "amount": Decimal("1000.00"),
            "status": OrderStatus.DELIVERED.value,
            "order_date": today - timedelta(days=12),
            "delivery_date": today - timedelta(days=8),
        },
        {
            "order_number": "ORD105",
            "customer_email": "priya@gmail.com",
            "product_name": "Monitor",
            "amount": Decimal("15000.00"),
            "status": OrderStatus.DELIVERED.value,
            "order_date": today - timedelta(days=15),
            "delivery_date": today - timedelta(days=10),
        },
        {
            "order_number": "ORD106",
            "customer_email": "neha@gmail.com",
            "product_name": "Smartwatch",
            "amount": Decimal("8000.00"),
            "status": OrderStatus.DELIVERED.value,
            "order_date": today - timedelta(days=5),
            "delivery_date": today - timedelta(days=2),
        },
    ]

    order_by_number = {}
    for item in orders_data:
        existing = (
            db.query(Order)
            .filter(Order.order_number == item["order_number"])
            .first()
        )
        if existing is None:
            customer = customer_by_email[item["customer_email"]]
            existing = Order(
                order_number=item["order_number"],
                customer_id=customer.id,
                product_name=item["product_name"],
                amount=item["amount"],
                status=item["status"],
                order_date=item["order_date"],
                delivery_date=item["delivery_date"],
            )
            db.add(existing)
            db.flush()
        order_by_number[existing.order_number] = existing

    return order_by_number


def seed_refunds(db: Session, order_by_number: dict) -> None:
    """Insert mock refunds idempotently, respecting the single-processed-refund rule."""
    now = datetime.now(timezone.utc)
    refunds_data = [
        {
            "order_number": "ORD101",
            "reason": "Damaged product",
            "amount": Decimal("55000.00"),
            "status": RefundStatus.PENDING.value,
            "created_at": now - timedelta(days=2),
        },
        {
            "order_number": "ORD104",
            "reason": "Wrong product",
            "amount": Decimal("1000.00"),
            "status": RefundStatus.APPROVED.value,
            "created_at": now - timedelta(days=4),
        },
    ]

    for item in refunds_data:
        order = order_by_number[item["order_number"]]
        existing = (
            db.query(Refund)
            .filter(
                Refund.order_id == order.id,
                Refund.reason == item["reason"],
                Refund.amount == item["amount"],
                Refund.status == item["status"],
            )
            .first()
        )
        if existing is not None:
            continue

        if item["status"] == RefundStatus.PROCESSED.value and has_processed_refund(db, order.id):
            raise ValueError(f"Order {order.order_number} already has a PROCESSED refund.")

        db.add(
            Refund(
                order_id=order.id,
                reason=item["reason"],
                amount=item["amount"],
                status=item["status"],
                created_at=item["created_at"],
            )
        )


def seed_users(db: Session, customer_by_email: dict) -> None:
    """Insert Customer and Admin login accounts idempotently (password: 1234567890)."""
    users_data = [
        {
            "email": "rahul@gmail.com",
            "name": "Rahul Sharma",
            "role": UserRole.CUSTOMER.value,
            "customer_id": customer_by_email["rahul@gmail.com"].id,
        },
        {
            "email": "priya@gmail.com",
            "name": "Priya Verma",
            "role": UserRole.CUSTOMER.value,
            "customer_id": customer_by_email["priya@gmail.com"].id,
        },
        {
            "email": "aman@gmail.com",
            "name": "Aman Gupta",
            "role": UserRole.CUSTOMER.value,
            "customer_id": customer_by_email["aman@gmail.com"].id,
        },
        {
            "email": "neha@gmail.com",
            "name": "Neha Kapoor",
            "role": UserRole.CUSTOMER.value,
            "customer_id": customer_by_email["neha@gmail.com"].id,
        },
        {
            "email": "admin@store.com",
            "name": "Store Admin",
            "role": UserRole.ADMIN.value,
            "customer_id": None,
        },
    ]

    for item in users_data:
        existing = db.query(User).filter(User.email == item["email"]).first()
        if existing is None:
            db.add(
                User(
                    email=item["email"],
                    name=item["name"],
                    role=item["role"],
                    password_hash=hash_password("1234567890"),
                    customer_id=item["customer_id"],
                )
            )


def seed() -> None:
    """Create tables if needed and populate mock data without duplicates."""
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        customer_by_email = seed_customers(db)
        seed_users(db, customer_by_email)
        order_by_number = seed_orders(db, customer_by_email)
        seed_refunds(db, order_by_number)
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    seed()
    print("Database seeded successfully.")
