from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from langgraph.types import Command
from sqlalchemy.orm import Session

from app.agent.graph import agent_graph
from app.auth import require_admin
from app.database import get_db
from app.models import Order, Refund
from app.routes.agent import REFUND_THREAD_MAP
from app.schemas import (
    AdminRefundActionResponse,
    AdminRefundDecisionRequest,
    RefundResponse,
)
from app.services.payment_service import process_approved_refund
from app.services.refund_service import approve_refund, reject_refund

router = APIRouter(tags=["Refunds"])


@router.get(
    "/orders/{order_number}/refunds",
    response_model=List[RefundResponse],
    status_code=status.HTTP_200_OK,
)
def get_order_refunds(order_number: str, db: Session = Depends(get_db)):
    """Return refund records for an order, or raise 404 if order does not exist."""
    order = db.query(Order).filter(Order.order_number == order_number.strip().upper()).first()
    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Order '{order_number}' not found.",
        )
    return (
        db.query(Refund)
        .filter(Refund.order_id == order.id)
        .order_by(Refund.id)
        .all()
    )


@router.get(
    "/admin/refunds",
    response_model=List[RefundResponse],
    status_code=status.HTTP_200_OK,
)
def admin_list_refunds(
    _admin: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Admin-only list of all refund records."""
    return db.query(Refund).order_by(Refund.id.desc()).all()


@router.get(
    "/admin/refunds/{refund_id}",
    response_model=RefundResponse,
    status_code=status.HTTP_200_OK,
)
def admin_get_refund(
    refund_id: int,
    _admin: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Admin-only refund status lookup."""
    refund = db.query(Refund).filter(Refund.id == refund_id).first()
    if refund is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Refund #{refund_id} not found.",
        )
    return refund


def _resume_refund_thread(
    refund_id: int,
    approved: bool,
    approver: str,
    note: Optional[str],
    simulate_failure: bool = False,
) -> Optional[str]:
    """Resume the interrupted LangGraph thread for refund_id if one exists."""
    thread_id = REFUND_THREAD_MAP.get(refund_id)
    if not thread_id:
        return None
    config = {"configurable": {"thread_id": thread_id}}
    snapshot = agent_graph.get_state(config)
    if not snapshot or not snapshot.next:
        return None

    resumed = agent_graph.invoke(
        Command(
            resume={
                "approved": approved,
                "approver": approver,
                "reason": note or "",
                "simulate_failure": simulate_failure,
            }
        ),
        config=config,
    )
    return resumed.get("response")


@router.post(
    "/admin/refunds/{refund_id}/approve",
    response_model=AdminRefundActionResponse,
    status_code=status.HTTP_200_OK,
)
def admin_approve_refund(
    refund_id: int,
    payload: Optional[AdminRefundDecisionRequest] = None,
    simulate_failure: bool = Query(default=False),
    admin: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Admin-only refund approval that resumes the interrupted LangGraph workflow."""
    note = payload.note if payload else None
    try:
        refund = approve_refund(db, refund_id=refund_id, approver=admin, note=note)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    agent_response = _resume_refund_thread(
        refund_id=refund_id,
        approved=True,
        approver=admin,
        note=note,
        simulate_failure=simulate_failure,
    )
    if agent_response is None:
        refund = process_approved_refund(
            db, refund_id=refund_id, simulate_failure=simulate_failure
        )
    else:
        db.refresh(refund)

    return AdminRefundActionResponse(
        refund=refund,
        agent_response=agent_response,
        status=refund.status,
    )


@router.post(
    "/admin/refunds/{refund_id}/reject",
    response_model=AdminRefundActionResponse,
    status_code=status.HTTP_200_OK,
)
def admin_reject_refund(
    refund_id: int,
    payload: Optional[AdminRefundDecisionRequest] = None,
    admin: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Admin-only refund rejection that resumes the interrupted LangGraph workflow."""
    note = payload.note if payload else None
    try:
        refund = reject_refund(db, refund_id=refund_id, approver=admin, note=note)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    agent_response = _resume_refund_thread(
        refund_id=refund_id,
        approved=False,
        approver=admin,
        note=note,
    )
    db.refresh(refund)
    return AdminRefundActionResponse(
        refund=refund,
        agent_response=agent_response,
        status=refund.status,
    )
