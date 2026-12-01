from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from app.agent.nodes import (
    check_refund_eligibility_node,
    classify_intent,
    create_refund_request_node,
    execute_cancellation_node,
    final_response,
    process_refund_node,
    reject_request_node,
    request_human_approval,
    retrieve_customer_orders,
    retrieve_order,
    validate_approval,
)
from app.agent.state import AgentIntent, AgentState


def route_after_intent(state: AgentState) -> str:
    """Route by classified intent and whether an order_number is present."""
    intent = state.get("intent")
    order_number = state.get("order_number")

    if intent == AgentIntent.LIST_ORDERS.value:
        return "retrieve_customer_orders"

    if intent in (
        AgentIntent.ORDER_STATUS.value,
        AgentIntent.CANCEL_ORDER.value,
        AgentIntent.REQUEST_REFUND.value,
    ):
        if order_number:
            return "retrieve_order"
        return "retrieve_customer_orders"

    return "final_response"


def route_after_retrieve_order(state: AgentState) -> str:
    """Branch after order ownership verification."""
    details = state.get("order_details") or {}
    if not details.get("found"):
        return "final_response"

    intent = state.get("intent")
    if intent == AgentIntent.CANCEL_ORDER.value:
        return "execute_cancellation"
    if intent == AgentIntent.REQUEST_REFUND.value:
        return "check_refund_eligibility"
    return "final_response"


def route_after_eligibility(state: AgentState) -> str:
    """Create refund request only when eligible and a return reason was provided."""
    eligibility = state.get("eligibility_result") or {}
    if eligibility.get("eligible") and not state.get("needs_clarification"):
        return "create_refund_request"
    return "final_response"


def route_after_approval(state: AgentState) -> str:
    """Route to payment simulation if approved, else reject."""
    decision = state.get("approval_decision") or {}
    if decision.get("approved"):
        return "process_refund"
    return "reject_request"


def build_agent_graph(checkpointer=None):
    """Compile and return the LangGraph customer-support StateGraph."""
    workflow = StateGraph(AgentState)

    workflow.add_node("classify_intent", classify_intent)
    workflow.add_node("retrieve_customer_orders", retrieve_customer_orders)
    workflow.add_node("retrieve_order", retrieve_order)
    workflow.add_node("check_refund_eligibility", check_refund_eligibility_node)
    workflow.add_node("create_refund_request", create_refund_request_node)
    workflow.add_node("request_human_approval", request_human_approval)
    workflow.add_node("validate_approval", validate_approval)
    workflow.add_node("process_refund", process_refund_node)
    workflow.add_node("reject_request", reject_request_node)
    workflow.add_node("execute_cancellation", execute_cancellation_node)
    workflow.add_node("final_response", final_response)

    workflow.add_edge(START, "classify_intent")
    workflow.add_conditional_edges(
        "classify_intent",
        route_after_intent,
        {
            "retrieve_customer_orders": "retrieve_customer_orders",
            "retrieve_order": "retrieve_order",
            "final_response": "final_response",
        },
    )
    workflow.add_conditional_edges(
        "retrieve_order",
        route_after_retrieve_order,
        {
            "execute_cancellation": "execute_cancellation",
            "check_refund_eligibility": "check_refund_eligibility",
            "final_response": "final_response",
        },
    )
    workflow.add_conditional_edges(
        "check_refund_eligibility",
        route_after_eligibility,
        {
            "create_refund_request": "create_refund_request",
            "final_response": "final_response",
        },
    )
    workflow.add_edge("create_refund_request", "request_human_approval")
    workflow.add_edge("request_human_approval", "validate_approval")
    workflow.add_conditional_edges(
        "validate_approval",
        route_after_approval,
        {
            "process_refund": "process_refund",
            "reject_request": "reject_request",
        },
    )

    workflow.add_edge("retrieve_customer_orders", "final_response")
    workflow.add_edge("execute_cancellation", "final_response")
    workflow.add_edge("process_refund", "final_response")
    workflow.add_edge("reject_request", "final_response")
    workflow.add_edge("final_response", END)

    if checkpointer is None:
        checkpointer = InMemorySaver()
    return workflow.compile(checkpointer=checkpointer)


agent_graph = build_agent_graph()
