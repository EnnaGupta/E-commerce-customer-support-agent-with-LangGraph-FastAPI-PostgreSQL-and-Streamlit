from datetime import date, datetime
from decimal import Decimal
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.models import OrderStatus, RefundStatus


class CustomerResponse(BaseModel):
    """Serialized customer representation."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    email: str
    phone: Optional[str] = None


class OrderResponse(BaseModel):
    """Serialized order representation."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    order_number: str
    customer_id: int
    product_name: str
    amount: Decimal
    status: OrderStatus
    order_date: date
    delivery_date: Optional[date] = None


class OrderDetailResponse(OrderResponse):
    """Serialized order with nested customer details."""

    customer: CustomerResponse


class RefundResponse(BaseModel):
    """Serialized refund representation."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    order_id: int
    customer_id: Optional[int] = None
    reason: str
    amount: Decimal
    status: RefundStatus
    created_at: datetime
    approved_by: Optional[str] = None
    approved_at: Optional[datetime] = None
    processed_at: Optional[datetime] = None
    idempotency_key: Optional[str] = None
    error_reason: Optional[str] = None


class AgentChatRequest(BaseModel):
    """Request payload for the customer-support agent (Day 2-5)."""

    customer_id: Optional[int] = None
    message: str = Field(..., min_length=1)
    thread_id: Optional[str] = None


class AgentChatResponse(BaseModel):
    """Response payload from the customer-support agent."""

    thread_id: Optional[str] = None
    response: str
    status: str = "completed"
    refund_id: Optional[int] = None


class ChatRequest(BaseModel):
    """Authenticated Day 5 chat request (customer identity comes from auth header)."""

    thread_id: str = Field(..., min_length=1)
    message: str = Field(..., min_length=1)


class ConversationMessageResponse(BaseModel):
    """Single message item in conversation history."""

    role: str
    content: str


class ConversationHistoryResponse(BaseModel):
    """Thread history response."""

    thread_id: str
    customer_id: int
    messages: List[ConversationMessageResponse]


class ConversationSummaryResponse(BaseModel):
    """Summary of a customer's conversation thread."""

    model_config = ConfigDict(from_attributes=True)

    thread_id: str
    updated_at: datetime


class AdminRefundDecisionRequest(BaseModel):
    """Optional note when an admin approves or rejects a refund."""

    note: Optional[str] = None


class AdminRefundActionResponse(BaseModel):
    """Response after admin approval/rejection and graph resumption."""

    refund: RefundResponse
    agent_response: Optional[str] = None
    status: str


class LoginRequest(BaseModel):
    """Email and password login request."""

    email: str = Field(..., min_length=3)
    password: str = Field(..., min_length=1)


class LoginResponse(BaseModel):
    """Authenticated user profile returned after login."""

    role: str
    name: str
    email: str
    customer_id: Optional[int] = None
    admin_token: Optional[str] = None
