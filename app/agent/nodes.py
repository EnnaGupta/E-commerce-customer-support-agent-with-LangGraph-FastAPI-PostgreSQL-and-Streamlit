import json
import os
import time
from typing import Any, Dict, Optional

from dotenv import load_dotenv
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.types import interrupt

from app.agent.prompts import (
    INTENT_SYSTEM_PROMPT,
    RESPONSE_SYSTEM_PROMPT,
)
from app.agent.state import AgentIntent, AgentState, IntentClassification
from app.agent.tools import (
    _normalize_order_number,
    check_refund_eligibility_tool,
    execute_order_cancellation,
    get_customer_orders_tool,
    get_order_details_tool,
)
from app.database import SessionLocal
from app.logging_config import get_structured_logger, log_event
from app.models import Refund, RefundStatus
from app.services.payment_service import process_approved_refund
from app.services.refund_service import create_refund_request, reject_refund

load_dotenv()

MODEL_NAME = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
_logger = get_structured_logger("customer_support.llm")


def _estimate_cost_usd(input_tokens: int, output_tokens: int) -> float:
    input_price = float(os.getenv("GEMINI_INPUT_PRICE_PER_1M", "0.15"))
    output_price = float(os.getenv("GEMINI_OUTPUT_PRICE_PER_1M", "0.60"))
    return round(
        (input_tokens / 1_000_000) * input_price
        + (output_tokens / 1_000_000) * output_price,
        6,
    )


def _log_llm_call(
    node_name: str, state: AgentState, start_time: float, ai_msg: Any = None
) -> None:
    latency_ms = (time.perf_counter() - start_time) * 1000
    usage = getattr(ai_msg, "usage_metadata", None) or {}
    input_tokens = int(usage.get("input_tokens", 0) or 0)
    output_tokens = int(usage.get("output_tokens", 0) or 0)
    cost_usd = _estimate_cost_usd(input_tokens, output_tokens)
    log_event(
        _logger,
        event_type="llm_call",
        status="success",
        customer_id=state.get("customer_id"),
        thread_id=state.get("thread_id"),
        latency_ms=latency_ms,
        graph_node=node_name,
        model=MODEL_NAME,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=cost_usd,
    )


def get_llm() -> ChatGoogleGenerativeAI:
    """Create the Gemini chat client with bounded timeout and retries."""
    api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if not api_key:
        raise RuntimeError(
            "GEMINI_API_KEY environment variable is not set. "
            "Please add your Gemini API key to .env."
        )
    return ChatGoogleGenerativeAI(
        model=MODEL_NAME,
        temperature=0,
        google_api_key=api_key,
        timeout=20,
        max_retries=2,
    )


def _clean_optional_str(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    cleaned = value.strip()
    if cleaned.lower() in {"", "null", "none", "n/a", "na", "nil", "unknown"}:
        return None
    return cleaned


def classify_intent(state: AgentState) -> Dict[str, Any]:
    """Classify customer intent and resolve explicit or thread-selected order numbers."""
    structured_llm = get_llm().with_structured_output(IntentClassification)

    selected = state.get("selected_order_number")
    history_messages = list(state.get("messages") or [])
    prompt_messages = [SystemMessage(content=INTENT_SYSTEM_PROMPT)]
    if selected:
        prompt_messages.append(
            SystemMessage(content=f"Active validated selected_order_number in this thread: {selected}")
        )
    prompt_messages.extend(history_messages[-6:])
    prompt_messages.append(HumanMessage(content=state["latest_message"]))

    start_time = time.perf_counter()
    result: IntentClassification = structured_llm.invoke(prompt_messages)
    _log_llm_call("classify_intent", state, start_time)
    raw_order = _clean_optional_str(result.order_number)
    order_number = _normalize_order_number(raw_order) if raw_order else None
    refund_reason = _clean_optional_str(result.refund_reason)

    return {
        "intent": result.intent,
        "order_number": order_number,
        "refund_reason": refund_reason,
        "customer_orders": None,
        "order_details": None,
        "eligibility_result": None,
        "cancellation_result": None,
        "refund_id": None,
        "refund_amount": None,
        "approval_decision": None,
        "processing_result": None,
        "needs_clarification": False,
        "response": "",
    }


def retrieve_customer_orders(state: AgentState) -> Dict[str, Any]:
    """Fetch all orders belonging to the trusted customer_id."""
    orders = get_customer_orders_tool.invoke({"customer_id": state["customer_id"]})
    intent = state.get("intent")
    needs_clarification = False
    order_details = None
    selected_order_number = state.get("selected_order_number")

    if intent in (AgentIntent.CANCEL_ORDER.value, AgentIntent.REQUEST_REFUND.value) and not state.get(
        "order_number"
    ):
        needs_clarification = True
    elif intent == AgentIntent.ORDER_STATUS.value and not state.get("order_number"):
        if len(orders) == 1:
            order_details = {**orders[0], "found": True}
            selected_order_number = orders[0]["order_number"]
        else:
            needs_clarification = True

    return {
        "customer_orders": orders,
        "order_details": order_details,
        "selected_order_number": selected_order_number,
        "needs_clarification": needs_clarification,
    }


def retrieve_order(state: AgentState) -> Dict[str, Any]:
    """Fetch a specific order only if it belongs to the trusted customer_id."""
    order_number = state.get("order_number") or ""
    details = get_order_details_tool.invoke(
        {
            "customer_id": state["customer_id"],
            "order_number": order_number,
        }
    )
    selected = details["order_number"] if details.get("found") else None
    return {
        "order_details": details,
        "selected_order_number": selected,
    }


def check_refund_eligibility_node(state: AgentState) -> Dict[str, Any]:
    """Deterministically evaluate refund eligibility from DB records and policy."""
    details = state.get("order_details") or {}
    order_number = details.get("order_number") or state.get("order_number") or ""
    reason = _clean_optional_str(state.get("refund_reason")) or ""
    eligibility = check_refund_eligibility_tool.invoke(
        {
            "customer_id": state["customer_id"],
            "order_number": order_number,
            "reason": reason,
        }
    )
    needs_reason = bool(eligibility.get("eligible") and not reason)
    return {
        "eligibility_result": eligibility,
        "needs_clarification": needs_reason,
    }


def create_refund_request_node(state: AgentState) -> Dict[str, Any]:
    """Create a PENDING_APPROVAL refund record in PostgreSQL."""
    eligibility = state.get("eligibility_result") or {}
    order_number = eligibility.get("order_number") or state.get("order_number") or ""
    reason = _clean_optional_str(state.get("refund_reason"))
    if not reason:
        raise ValueError("Return reason is required before creating a refund request.")
    db = SessionLocal()
    try:
        refund = create_refund_request(
            db,
            customer_id=state["customer_id"],
            order_number=order_number,
            reason=reason,
        )
        return {
            "refund_id": refund.id,
            "refund_amount": str(refund.amount),
            "messages": [
                AIMessage(
                    content=(
                        f"Refund request #{refund.id} for order {order_number} "
                        f"(amount ₹{refund.amount}) has been created and is awaiting admin approval."
                    )
                )
            ],
        }
    finally:
        db.close()


def request_human_approval(state: AgentState) -> Dict[str, Any]:
    """Pause the LangGraph workflow for authorized admin approval."""
    decision = interrupt(
        {
            "refund_id": state["refund_id"],
            "order_number": (state.get("order_details") or {}).get("order_number")
            or state.get("order_number"),
            "amount": state["refund_amount"],
            "message": "Approve this refund?",
        }
    )
    return {"approval_decision": decision}


def validate_approval(state: AgentState) -> Dict[str, Any]:
    """Validate admin approval payload and verify DB refund status."""
    decision = state.get("approval_decision") or {}
    refund_id = state.get("refund_id")
    approved = bool(decision.get("approved", False))
    approver = str(decision.get("approver") or "admin")

    db = SessionLocal()
    try:
        refund = db.query(Refund).filter(Refund.id == refund_id).first()
        if refund is None:
            return {
                "approval_decision": {
                    "approved": False,
                    "approver": approver,
                    "reason": "Refund record not found.",
                }
            }
        if refund.status == RefundStatus.REJECTED.value:
            approved = False
        elif refund.status == RefundStatus.APPROVED.value:
            approved = True
        return {
            "approval_decision": {
                "approved": approved,
                "approver": approver,
                "simulate_failure": bool(decision.get("simulate_failure", False)),
                "reason": decision.get("reason") or "",
            }
        }
    finally:
        db.close()


def process_refund_node(state: AgentState) -> Dict[str, Any]:
    """Execute simulated payment processing for an APPROVED refund."""
    refund_id = state["refund_id"]
    decision = state.get("approval_decision") or {}
    simulate_failure = bool(decision.get("simulate_failure", False))

    db = SessionLocal()
    try:
        refund = process_approved_refund(
            db,
            refund_id=refund_id,
            simulate_failure=simulate_failure,
        )
        return {
            "processing_result": {
                "refund_id": refund.id,
                "status": refund.status,
                "amount": str(refund.amount),
                "error_reason": refund.error_reason,
            }
        }
    except Exception as exc:
        return {
            "processing_result": {
                "refund_id": refund_id,
                "status": RefundStatus.FAILED.value,
                "error_reason": str(exc),
            }
        }
    finally:
        db.close()


def reject_request_node(state: AgentState) -> Dict[str, Any]:
    """Ensure rejected refund is recorded as REJECTED and never processed."""
    refund_id = state["refund_id"]
    decision = state.get("approval_decision") or {}
    approver = str(decision.get("approver") or "admin")
    note = str(decision.get("reason") or "Rejected by administrator.")

    db = SessionLocal()
    try:
        refund = db.query(Refund).filter(Refund.id == refund_id).first()
        if refund and refund.status in (
            RefundStatus.PENDING_APPROVAL.value,
            RefundStatus.PENDING.value,
        ):
            refund = reject_refund(db, refund_id=refund_id, approver=approver, note=note)
        return {
            "processing_result": {
                "refund_id": refund_id,
                "status": refund.status if refund else RefundStatus.REJECTED.value,
                "error_reason": note,
            }
        }
    finally:
        db.close()


def execute_cancellation_node(state: AgentState) -> Dict[str, Any]:
    """Execute transactional order cancellation for an owned PROCESSING order."""
    details = state.get("order_details") or {}
    order_number = details.get("order_number") or state.get("order_number") or ""
    result = execute_order_cancellation(state["customer_id"], order_number)
    return {"cancellation_result": result}


def final_response(state: AgentState) -> Dict[str, Any]:
    """Generate a grounded natural-language response from verified backend context."""
    context = {
        "intent": state.get("intent"),
        "order_number": state.get("order_number"),
        "selected_order_number": state.get("selected_order_number"),
        "needs_clarification": state.get("needs_clarification", False),
        "customer_orders": state.get("customer_orders"),
        "order_details": state.get("order_details"),
        "eligibility_result": state.get("eligibility_result"),
        "cancellation_result": state.get("cancellation_result"),
        "refund_id": state.get("refund_id"),
        "refund_amount": state.get("refund_amount"),
        "processing_result": state.get("processing_result"),
    }

    user_prompt = (
        f"Customer message: {state['latest_message']}\n\n"
        f"Verified backend context:\n{json.dumps(context, indent=2)}"
    )

    start_time = time.perf_counter()
    ai_msg = get_llm().invoke(
        [
            SystemMessage(content=RESPONSE_SYSTEM_PROMPT),
            HumanMessage(content=user_prompt),
        ]
    )
    _log_llm_call("final_response", state, start_time, ai_msg)
    reply_text = str(ai_msg.content).strip()

    return {
        "response": reply_text,
        "messages": [AIMessage(content=reply_text)],
    }
