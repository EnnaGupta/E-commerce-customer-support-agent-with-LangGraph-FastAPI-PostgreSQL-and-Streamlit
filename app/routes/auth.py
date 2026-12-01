import os

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth import verify_password
from app.database import get_db
from app.models import User, UserRole
from app.schemas import LoginRequest, LoginResponse

router = APIRouter(prefix="/auth", tags=["Auth"])


@router.post("/login", response_model=LoginResponse, status_code=status.HTTP_200_OK)
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    """Authenticate a customer or admin user using email and password."""
    email = payload.email.strip().lower()
    user = db.query(User).filter(User.email == email).first()
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    admin_token = (
        os.getenv("ADMIN_TOKEN", "dev-admin-token")
        if user.role == UserRole.ADMIN.value
        else None
    )
    return LoginResponse(
        role=user.role,
        name=user.name,
        email=user.email,
        customer_id=user.customer_id,
        admin_token=admin_token,
    )
