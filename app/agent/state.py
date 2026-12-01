from enum import Enum
from typing import Annotated, Any, Dict, List, Literal, Optional, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages
from pydantic import BaseModel, Field


class AgentIntent(str, Enum):
    ORDER_STATUS = "ORDER_STATUS"
    LIST_ORDERS = "LIST_ORDERS"
    CANCEL_ORDER = "CANCEL_ORDER"
    REQUEST_REFUND = "REQUEST_REFUND"
    OTHER = "OTHER"


class IntentClassification(BaseModel):
    """Structured output for customer intent classification."""

    intent: Literal[
        "ORDER_STATUS",
        "LIST_ORDERS",
        "CANCEL_ORDER",
        "REQUEST_REFUND",
        "OTHER",
    ] = Field(description="Classified intent of the customer's latest message.")
    order_number: Optional[str] = Field(
        default=None,
        description=(
            "Explicit order number mentioned in the message or unambiguously referenced "
            "from conversation context (e.g., ORD102). Normalize 'order105' to 'ORD105'. "
            "Never invent an order number."
        ),
    )
    refund_reason: Optional[str] = Field(
        default=None,
        description=(
            "Explicit reason for a return or refund if provided by the customer "
            "(e.g., 'Damaged product', 'Wrong item'). None if not stated."
        ),
    )


class AgentState(TypedDict):
    """Typed LangGraph state persisted per thread_id."""

    customer_id: int
    thread_id: str
    messages: Annotated[List[AnyMessage], add_messages]
    latest_message: str
    intent: Optional[str]
    order_number: Optional[str]
    refund_reason: Optional[str]
    selected_order_number: Optional[str]
    customer_orders: Optional[List[Dict[str, Any]]]
    order_details: Optional[Dict[str, Any]]
    eligibility_result: Optional[Dict[str, Any]]
    cancellation_result: Optional[Dict[str, Any]]
    refund_id: Optional[int]
    refund_amount: Optional[str]
    approval_decision: Optional[Dict[str, Any]]
    processing_result: Optional[Dict[str, Any]]
    needs_clarification: bool
    response: str
