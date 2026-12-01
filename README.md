# E-commerce Customer Support Agent

An AI customer support backend and Streamlit portal built with **FastAPI**, **LangGraph**, **PostgreSQL**, **Google Gemini**, and **Streamlit**.

> **Note:** This is a local/demo project. Payment and refund processing is **simulated** (`app/services/payment_service.py`), and conversation checkpoints use LangGraph's `InMemorySaver`.

## Features

- **Customer & Admin Login** (`POST /auth/login`) backed by PostgreSQL `users`
- **Order Lookup & Cancellation** (`PROCESSING` orders can be cancelled; `SHIPPED`/`DELIVERED` cannot)
- **Return & Refund Workflow** with deterministic 7-day return-window validation, return-reason prompting, and LangGraph `interrupt()` / `Command(resume=...)` human-in-the-loop admin approval
- **Thread-Scoped Memory & Ownership** (`ConversationThread` table + `InMemorySaver`)
- **Evaluation Suite & Dashboard** (`evals/run_eval.py` + `frontend/evaluation_dashboard.py`)

## Project Structure

```text
customer-support-agent/
├── app/
│   ├── agent/          # LangGraph state, prompts, tools, nodes, graph
│   ├── routes/         # FastAPI routes (auth, customers, orders, refunds, agent)
│   ├── services/       # Refund, cancellation, and simulated payment services
│   ├── auth.py
│   ├── database.py
│   ├── logging_config.py
│   ├── main.py
│   ├── models.py
│   ├── schemas.py
│   └── seed.py
├── data/
│   ├── refund_policy.txt
│   └── return_policy.txt
├── evals/
│   ├── agent_eval.json
│   ├── security_eval.json
│   ├── results_v1.csv
│   └── run_eval.py
├── frontend/
│   ├── evaluation_dashboard.py
│   └── streamlit_app.py
├── .env.example
├── .gitignore
├── README.md
└── requirements.txt
```

## Setup & Run Locally

1. **Create virtual environment & install dependencies**:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   python -m pip install --upgrade pip
   pip install -r requirements.txt
   ```

2. **Configure `.env`**:
   ```bash
   cp .env.example .env
   ```
   Set `DATABASE_URL` (PostgreSQL `customer_support` database) and `GEMINI_API_KEY`.

3. **Seed PostgreSQL mock data**:
   ```bash
   python -m app.seed
   ```

4. **Run FastAPI backend**:
   ```bash
   uvicorn app.main:app --reload
   ```
   API docs: `http://127.0.0.1:8000/docs`

5. **Run Streamlit Customer & Admin UI**:
   ```bash
   streamlit run frontend/streamlit_app.py
   ```
   Demo logins (password for all: `1234567890`):
   - Admin: `admin@store.com`
   - Customers: `rahul@gmail.com`, `priya@gmail.com`, `aman@gmail.com`, `neha@gmail.com`

6. **Run Evaluations & Dashboard** (optional):
   ```bash
   PYTHONPATH=. python evals/run_eval.py --category all
   streamlit run frontend/evaluation_dashboard.py
   ```
