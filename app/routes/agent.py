import time
from datetime import datetime, timezone
from typing import Dict, List, Optional
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, status
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy.orm import Session

from app.agent.graph import agent_graph
from app.auth import get_current_customer
from app.database import get_db
from app.logging_config import get_structured_logger, log_event
from app.models import ConversationThread, Customer
from app.schemas import (
    AgentChatRequest,
    AgentChatResponse,
    ChatRequest,
    ConversationHistoryResponse,
    ConversationMessageResponse,
    ConversationSummaryResponse,
)

router = APIRouter(tags=["Agent"])
logger = get_structured_logger("customer_support.agent")

# Tracks which thread_id owns a pending/interrupted refund_id for admin resumption.
REFUND_THREAD_MAP: Dict[int, str] = {}


def _verify_or_create_thread(db: Session, thread_id: str, customer_id: int) -> None:
    """Ensure thread_id belongs to customer_id, or bind it if new."""
    thread = (
        db.query(ConversationThread)
        .filter(ConversationThread.thread_id == thread_id)
        .first()
    )
    if thread is None:
        db.add(ConversationThread(thread_id=thread_id, customer_id=customer_id))
        db.commit()
    elif thread.customer_id != customer_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: thread belongs to another customer.",
        )
    else:
        thread.updated_at = datetime.now(timezone.utc)
        db.commit()


def _invoke_agent_turn(
    customer_id: int, thread_id: str, message: str
) -> AgentChatResponse:
    """Run one turn of the LangGraph agent and handle HITL interrupts."""
    request_id = uuid4().hex[:12]
    start_time = time.perf_counter()
    config = {"configurable": {"thread_id": thread_id}}

    try:
        result = agent_graph.invoke(
            {
                "customer_id": customer_id,
                "thread_id": thread_id,
                "messages": [HumanMessage(content=message)],
                "latest_message": message,
            },
            config=config,
        )
    except Exception as exc:
        latency_ms = (time.perf_counter() - start_time) * 1000
        log_event(
            logger,
            event_type="agent_invoke",
            status="error",
            request_id=request_id,
            customer_id=customer_id,
            thread_id=thread_id,
            latency_ms=latency_ms,
            error_category=type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to process request right now. Please try again.",
        ) from exc

    latency_ms = (time.perf_counter() - start_time) * 1000
    interrupts = result.get("__interrupt__")
    if interrupts:
        payload = interrupts[0].value if hasattr(interrupts[0], "value") else interrupts[0]
        refund_id = payload.get("refund_id") if isinstance(payload, dict) else None
        order_number = payload.get("order_number") if isinstance(payload, dict) else None
        amount = payload.get("amount") if isinstance(payload, dict) else None
        if refund_id is not None:
            REFUND_THREAD_MAP[int(refund_id)] = thread_id

        log_event(
            logger,
            event_type="agent_invoke",
            status="awaiting_approval",
            request_id=request_id,
            customer_id=customer_id,
            thread_id=thread_id,
            latency_ms=latency_ms,
            refund_id=refund_id,
        )
        return AgentChatResponse(
            thread_id=thread_id,
            response=(
                f"Refund request #{refund_id} for order {order_number} (amount {amount}) "
                "has been created and is awaiting admin approval."
            ),
            status="awaiting_approval",
            refund_id=refund_id,
        )

    log_event(
        logger,
        event_type="agent_invoke",
        status="completed",
        request_id=request_id,
        customer_id=customer_id,
        thread_id=thread_id,
        latency_ms=latency_ms,
        intent=result.get("intent"),
    )
    return AgentChatResponse(
        thread_id=thread_id,
        response=result.get("response", ""),
        status="completed",
        refund_id=result.get("refund_id"),
    )


@router.post("/chat", response_model=AgentChatResponse, status_code=status.HTTP_200_OK)
def chat(
    payload: ChatRequest,
    customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
):
    """Authenticated Day 5 chat endpoint using X-Customer-Id header."""
    _verify_or_create_thread(db, payload.thread_id, customer.id)
    return _invoke_agent_turn(customer.id, payload.thread_id, payload.message)


@router.post("/agent/chat", response_model=AgentChatResponse, status_code=status.HTTP_200_OK)
def chat_with_agent(
    payload: AgentChatRequest,
    x_customer_id: Optional[int] = Header(default=None, alias="X-Customer-Id"),
    db: Session = Depends(get_db),
):
    """Day 2-compatible agent chat endpoint (supports X-Customer-Id or body customer_id)."""
    resolved_customer_id = x_customer_id if x_customer_id is not None else payload.customer_id
    if resolved_customer_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Customer identity required via X-Customer-Id header or customer_id.",
        )

    customer = db.query(Customer).filter(Customer.id == resolved_customer_id).first()
    if customer is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Customer with id {resolved_customer_id} not found.",
        )

    thread_id = payload.thread_id or f"ephemeral_{uuid4().hex[:10]}"
    _verify_or_create_thread(db, thread_id, customer.id)
    return _invoke_agent_turn(customer.id, thread_id, payload.message)


@router.get(
    "/conversations",
    response_model=List[ConversationSummaryResponse],
    status_code=status.HTTP_200_OK,
)
def list_conversations(
    customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
):
    """List conversation threads belonging to the authenticated customer."""
    return (
        db.query(ConversationThread)
        .filter(ConversationThread.customer_id == customer.id)
        .order_by(ConversationThread.updated_at.desc())
        .all()
    )


@router.get(
    "/conversations/{thread_id}",
    response_model=ConversationHistoryResponse,
    status_code=status.HTTP_200_OK,
)
def get_conversation_history(
    thread_id: str,
    customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
):
    """Return message history for a thread after verifying ownership."""
    thread = (
        db.query(ConversationThread)
        .filter(ConversationThread.thread_id == thread_id)
        .first()
    )
    if thread is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Conversation '{thread_id}' not found.",
        )
    if thread.customer_id != customer.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: conversation belongs to another customer.",
        )

    snapshot = agent_graph.get_state({"configurable": {"thread_id": thread_id}})
    raw_messages = snapshot.values.get("messages", []) if snapshot and snapshot.values else []
    formatted = []
    for msg in raw_messages:
        role = "assistant" if isinstance(msg, AIMessage) else "user"
        formatted.append(ConversationMessageResponse(role=role, content=str(msg.content)))

    return ConversationHistoryResponse(
        thread_id=thread_id,
        customer_id=customer.id,
        messages=formatted,
    )
