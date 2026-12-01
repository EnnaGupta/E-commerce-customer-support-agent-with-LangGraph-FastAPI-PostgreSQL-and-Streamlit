from fastapi import FastAPI

from app.database import ensure_schema_updates
from app.routes import agent, auth, customers, orders, refunds

ensure_schema_updates()

app = FastAPI(
    title="Customer Support Agent API",
    description="LangGraph E-commerce Customer Support Resolution Agent (Days 1-5).",
    version="1.0.0",
)

app.include_router(auth.router)
app.include_router(customers.router)
app.include_router(orders.router)
app.include_router(refunds.router)
app.include_router(agent.router)
