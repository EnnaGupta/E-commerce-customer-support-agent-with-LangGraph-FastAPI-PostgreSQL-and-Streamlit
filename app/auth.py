import hashlib
import hmac
import os
from typing import Optional

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Customer


def hash_password(password: str, salt: Optional[str] = None) -> str:
    """Hash a password using PBKDF2-HMAC-SHA256 with a random salt."""
    if salt is None:
        salt = os.urandom(16).hex()
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000)
    return f"{salt}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored PBKDF2 hash."""
    if "$" not in stored_hash:
        return False
    salt, expected_hex = stored_hash.split("$", 1)
    candidate = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000
    ).hex()
    return hmac.compare_digest(candidate, expected_hex)


def get_current_customer(
    x_customer_id: Optional[int] = Header(default=None, alias="X-Customer-Id"),
    db: Session = Depends(get_db),
) -> Customer:
    """Authenticate and return the current customer from the X-Customer-Id header."""
    if x_customer_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-Customer-Id authentication header.",
        )
    customer = db.query(Customer).filter(Customer.id == x_customer_id).first()
    if customer is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Customer with id {x_customer_id} not found.",
        )
    return customer


def get_optional_customer_id(
    x_customer_id: Optional[int] = Header(default=None, alias="X-Customer-Id"),
) -> Optional[int]:
    """Return X-Customer-Id if provided, else None (for Day 1 backward compatibility)."""
    return x_customer_id


def require_admin(
    x_admin_token: Optional[str] = Header(default=None, alias="X-Admin-Token"),
    x_admin_user: str = Header(default="admin", alias="X-Admin-User"),
) -> str:
    """Verify admin authorization token and return the admin actor identifier."""
    expected_token = os.getenv("ADMIN_TOKEN", "dev-admin-token")
    if not x_admin_token or x_admin_token != expected_token:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Unauthorized: valid X-Admin-Token header required.",
        )
    return x_admin_user
