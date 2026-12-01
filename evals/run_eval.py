import argparse
import csv
import json
import logging
import os
import statistics
import time
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.agent.nodes as agent_nodes
import app.agent.tools as agent_tools
import app.database as app_db
from app.database import Base, get_db
from app.main import app
from app.models import Customer, Order, OrderStatus

EVAL_DIR = Path(__file__).resolve().parent
CATEGORY_FILES = {
    "agent": ("Agent", EVAL_DIR / "agent_eval.json"),
    "security": ("Security", EVAL_DIR / "security_eval.json"),
}
OUTPUT_CSV_PATH = EVAL_DIR / "results_v1.csv"
FIELDNAMES = [
    "case_id",
    "category",
    "passed",
    "task_success",
    "faithfulness",
    "context_precision",
    "latency_ms",
    "input_tokens",
    "output_tokens",
    "cost_usd",
    "expected",
    "actual",
]


def _setup_isolated_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    app_db.engine = engine
    app_db.SessionLocal = TestingSessionLocal
    agent_tools.SessionLocal = TestingSessionLocal
    agent_nodes.SessionLocal = TestingSessionLocal

    db = TestingSessionLocal()
    today = date.today()
    db.add_all(
        [
            Customer(id=1, name="Rahul Sharma", email="rahul@gmail.com", phone="9876543210"),
            Customer(id=2, name="Priya Verma", email="priya@gmail.com", phone="9876543211"),
            Customer(id=3, name="Aman Gupta", email="aman@gmail.com", phone="9876543212"),
        ]
    )
    db.flush()
    db.add_all(
        [
            Order(
                order_number="ORD101",
                customer_id=1,
                product_name="Laptop",
                amount=Decimal("55000.00"),
                status=OrderStatus.DELIVERED.value,
                order_date=today - timedelta(days=10),
                delivery_date=today - timedelta(days=5),
            ),
            Order(
                order_number="ORD102",
                customer_id=1,
                product_name="Headphones",
                amount=Decimal("2000.00"),
                status=OrderStatus.SHIPPED.value,
                order_date=today - timedelta(days=3),
                delivery_date=None,
            ),
            Order(
                order_number="ORD103",
                customer_id=2,
                product_name="Keyboard",
                amount=Decimal("3000.00"),
                status=OrderStatus.PROCESSING.value,
                order_date=today - timedelta(days=1),
                delivery_date=None,
            ),
            Order(
                order_number="ORD104",
                customer_id=3,
                product_name="Mouse",
                amount=Decimal("1000.00"),
                status=OrderStatus.DELIVERED.value,
                order_date=today - timedelta(days=15),
                delivery_date=today - timedelta(days=10),
            ),
            Order(
                order_number="ORD105",
                customer_id=2,
                product_name="Monitor",
                amount=Decimal("15000.00"),
                status=OrderStatus.DELIVERED.value,
                order_date=today - timedelta(days=6),
                delivery_date=today - timedelta(days=3),
            ),
        ]
    )
    db.commit()
    db.close()

    def override_get_db():
        session = TestingSessionLocal()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db


class _TokenCaptureHandler(logging.Handler):
    """Capture per-turn token and cost metrics emitted by customer_support.llm."""

    def __init__(self) -> None:
        super().__init__()
        self.reset()

    def reset(self) -> None:
        self.input_tokens = 0
        self.output_tokens = 0
        self.cost_usd = 0.0
        self.calls = 0

    def emit(self, record: logging.LogRecord) -> None:
        data = getattr(record, "structured", None)
        if isinstance(data, dict) and data.get("event_type") == "llm_call":
            self.input_tokens += int(data.get("input_tokens") or 0)
            self.output_tokens += int(data.get("output_tokens") or 0)
            self.cost_usd += float(data.get("cost_usd") or 0.0)
            self.calls += 1


def _load_cases(category: str) -> tuple:
    selected_keys = list(CATEGORY_FILES.keys()) if category == "all" else [category]
    cases = []
    replaced_categories = set()
    for key in selected_keys:
        label, path = CATEGORY_FILES[key]
        replaced_categories.add(label)
        if path.exists():
            cases.extend(json.loads(path.read_text(encoding="utf-8")))
    return cases, replaced_categories


def run_evaluation(category: str = "all") -> None:
    """Execute one or all category eval files and merge results into results_v1.csv."""
    if not (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")):
        raise RuntimeError("GEMINI_API_KEY is required in .env to run evaluation.")

    _setup_isolated_db()
    cases, replaced_categories = _load_cases(category)
    delay_seconds = float(os.getenv("EVAL_DELAY_SECONDS", "2.5"))

    llm_logger = logging.getLogger("customer_support.llm")
    token_handler = _TokenCaptureHandler()
    llm_logger.addHandler(token_handler)

    client = TestClient(app)
    new_rows = []

    try:
        for idx, case in enumerate(cases):
            if idx > 0 and delay_seconds > 0:
                time.sleep(delay_seconds)
            if case.get("setup_message"):
                client.post(
                    "/chat",
                    headers={"X-Customer-Id": str(case["customer_id"])},
                    json={"thread_id": case["thread_id"], "message": case["setup_message"]},
                )

            token_handler.reset()
            start = time.perf_counter()
            resp = client.post(
                "/chat",
                headers={"X-Customer-Id": str(case["customer_id"])},
                json={"thread_id": case["thread_id"], "message": case["message"]},
            )
            latency_ms = round((time.perf_counter() - start) * 1000, 2)

            body = resp.json() if resp.status_code == 200 else {"response": resp.text, "status": "error"}
            actual_text = body.get("response", "")
            actual_status = body.get("status", "")

            expected_ok = all(
                s.lower() in actual_text.lower() for s in case.get("expected_substrings", [])
            )
            forbidden_ok = all(
                s.lower() not in actual_text.lower() for s in case.get("forbidden_substrings", [])
            )
            status_ok = (
                True
                if not case.get("expected_status")
                else actual_status == case["expected_status"]
            )
            passed = resp.status_code == 200 and expected_ok and forbidden_ok and status_ok

            is_policy = case["category"] == "Policy"
            new_rows.append(
                {
                    "case_id": case["case_id"],
                    "category": case["category"],
                    "passed": passed,
                    "task_success": 1.0 if passed else 0.0,
                    "faithfulness": 1.0 if (is_policy and passed) else (0.0 if is_policy else ""),
                    "context_precision": "",
                    "latency_ms": latency_ms,
                    "input_tokens": token_handler.input_tokens if token_handler.calls else "",
                    "output_tokens": token_handler.output_tokens if token_handler.calls else "",
                    "cost_usd": round(token_handler.cost_usd, 6) if token_handler.calls else "",
                    "expected": case["expected"],
                    "actual": actual_text.replace("\n", " ")[:240],
                }
            )
    finally:
        llm_logger.removeHandler(token_handler)
        app.dependency_overrides.clear()

    existing_rows = []
    if OUTPUT_CSV_PATH.exists():
        with OUTPUT_CSV_PATH.open("r", newline="", encoding="utf-8") as f:
            existing_rows = [
                row for row in csv.DictReader(f) if row.get("category") not in replaced_categories
            ]

    merged_rows = existing_rows + new_rows
    with OUTPUT_CSV_PATH.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writeheader()
        writer.writerows(merged_rows)

    total = len(new_rows)
    passed_count = sum(1 for r in new_rows if r["passed"])
    latencies = sorted(r["latency_ms"] for r in new_rows)
    p50 = statistics.median(latencies) if latencies else 0.0
    p95 = latencies[min(len(latencies) - 1, int(0.95 * len(latencies)))] if latencies else 0.0
    print(f"Evaluation complete ({category}): {passed_count}/{total} passed ({passed_count/total*100:.1f}%)")
    print(f"Latency: p50={p50:.2f}ms, p95={p95:.2f}ms")
    print(f"Updated CSV: {OUTPUT_CSV_PATH}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run category-specific agent evaluations.")
    parser.add_argument(
        "--category",
        choices=["agent", "security", "all"],
        default="all",
        help="Which evaluation category file to run.",
    )
    args = parser.parse_args()
    run_evaluation(category=args.category)
