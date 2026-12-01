import os
from uuid import uuid4

import httpx
import streamlit as st

API_BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8000")

st.set_page_config(page_title="Customer Support Portal", page_icon="🛒", layout="wide")


def _init_session() -> None:
    defaults = {
        "role": None,
        "customer": None,
        "admin_token": None,
        "thread_id": f"conv_{uuid4().hex[:8]}",
        "messages": [],
        "pending_refund_id": None,
        "admin_refunds": [],
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def _fetch_customers() -> list:
    try:
        resp = httpx.get(f"{API_BASE_URL}/customers", timeout=5.0)
        if resp.status_code == 200:
            return resp.json()
    except Exception:
        pass
    return []


def _logout() -> None:
    st.session_state.role = None
    st.session_state.customer = None
    st.session_state.admin_token = None
    st.session_state.thread_id = f"conv_{uuid4().hex[:8]}"
    st.session_state.messages = []
    st.session_state.pending_refund_id = None
    st.session_state.admin_refunds = []
    st.rerun()


def _load_latest_conversation(customer_id: int) -> None:
    """Load the customer's most recent conversation thread and messages if available."""
    try:
        threads_resp = httpx.get(
            f"{API_BASE_URL}/conversations",
            headers={"X-Customer-Id": str(customer_id)},
            timeout=5.0,
        )
        if threads_resp.status_code == 200 and threads_resp.json():
            latest_thread_id = threads_resp.json()[0]["thread_id"]
            hist_resp = httpx.get(
                f"{API_BASE_URL}/conversations/{latest_thread_id}",
                headers={"X-Customer-Id": str(customer_id)},
                timeout=5.0,
            )
            if hist_resp.status_code == 200:
                st.session_state.thread_id = latest_thread_id
                st.session_state.messages = hist_resp.json().get("messages", [])
                return
    except Exception:
        pass
    st.session_state.thread_id = f"conv_{uuid4().hex[:8]}"
    st.session_state.messages = []


def _render_login() -> None:
    st.title("🛒 E-commerce Customer Support Portal")
    st.caption("Sign in with your Customer or Admin account.")

    with st.form("login_form"):
        email_input = st.text_input("Email", placeholder="rahul@gmail.com or admin@store.com")
        password_input = st.text_input("Password", type="password", placeholder="Enter password")
        submitted = st.form_submit_button("Sign In", type="primary")

    if submitted:
        try:
            resp = httpx.post(
                f"{API_BASE_URL}/auth/login",
                json={"email": email_input, "password": password_input},
                timeout=10.0,
            )
            if resp.status_code == 200:
                user = resp.json()
                if user["role"] == "ADMIN":
                    st.session_state.role = "admin"
                    st.session_state.admin_token = user["admin_token"]
                    st.session_state.admin_name = user["name"]
                    st.rerun()
                else:
                    st.session_state.role = "customer"
                    st.session_state.customer = {
                        "id": user["customer_id"],
                        "name": user["name"],
                        "email": user["email"],
                    }
                    st.session_state.pending_refund_id = None
                    _load_latest_conversation(user["customer_id"])
                    st.rerun()
            else:
                st.error("Invalid email or password.")
        except Exception as exc:
            st.error(f"Could not reach backend API: {exc}")


def _render_customer_portal() -> None:
    customer = st.session_state.customer
    customer_id = customer["id"]

    with st.sidebar:
        st.subheader(f"Welcome, {customer['name']}")
        st.caption(customer["email"])

        if st.button("Refresh Chat", use_container_width=True):
            hist_resp = httpx.get(
                f"{API_BASE_URL}/conversations/{st.session_state.thread_id}",
                headers={"X-Customer-Id": str(customer_id)},
                timeout=5.0,
            )
            if hist_resp.status_code == 200:
                st.session_state.messages = hist_resp.json().get("messages", [])
                st.session_state.pending_refund_id = None
            st.rerun()

        if st.button("New Conversation", use_container_width=True):
            st.session_state.thread_id = f"conv_{uuid4().hex[:8]}"
            st.session_state.messages = []
            st.session_state.pending_refund_id = None
            st.rerun()

        if st.button("Sign Out", use_container_width=True):
            _logout()

        st.divider()
        st.subheader("Your Orders")
        try:
            orders_resp = httpx.get(
                f"{API_BASE_URL}/customers/me/orders",
                headers={"X-Customer-Id": str(customer_id)},
                timeout=5.0,
            )
            if orders_resp.status_code == 200:
                for order in orders_resp.json():
                    refund_badge = ""
                    ref_resp = httpx.get(
                        f"{API_BASE_URL}/orders/{order['order_number']}/refunds",
                        timeout=5.0,
                    )
                    if ref_resp.status_code == 200 and ref_resp.json():
                        latest_ref = ref_resp.json()[-1]
                        refund_badge = f" | Refund: `{latest_ref['status']}`"
                    st.markdown(
                        f"- **{order['order_number']}**: {order['product_name']} "
                        f"(`{order['status']}`){refund_badge} — ₹{order['amount']}"
                    )
        except Exception:
            st.caption("Unable to load orders.")

    st.title("🛒 Customer Support Chat")

    if st.session_state.pending_refund_id:
        st.info(
            f"Refund request #{st.session_state.pending_refund_id} has been submitted "
            "and is awaiting admin approval."
        )

    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])

    if prompt := st.chat_input("Ask about your orders, return policy, cancellations, or refunds..."):
        st.session_state.messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)

        try:
            response = httpx.post(
                f"{API_BASE_URL}/chat",
                headers={"X-Customer-Id": str(customer_id)},
                json={"thread_id": st.session_state.thread_id, "message": prompt},
                timeout=30.0,
            )
            if response.status_code == 200:
                data = response.json()
                reply = data["response"]
                if data.get("status") == "awaiting_approval":
                    st.session_state.pending_refund_id = data.get("refund_id")
                else:
                    st.session_state.pending_refund_id = None
            else:
                reply = f"Error {response.status_code}: {response.text}"
        except Exception as exc:
            reply = f"Connection error: {exc}"

        st.session_state.messages.append({"role": "assistant", "content": reply})
        with st.chat_message("assistant"):
            st.markdown(reply)


def _render_admin_portal() -> None:
    admin_token = st.session_state.admin_token
    admin_name = st.session_state.get("admin_name", "admin")

    with st.sidebar:
        st.subheader(f"Admin: {admin_name}")
        if st.button("Refresh Refunds", use_container_width=True):
            resp = httpx.get(
                f"{API_BASE_URL}/admin/refunds",
                headers={"X-Admin-Token": admin_token},
                timeout=10.0,
            )
            if resp.status_code == 200:
                st.session_state.admin_refunds = resp.json()
                st.rerun()
        if st.button("Sign Out", use_container_width=True):
            _logout()

    st.title("🛡️ Admin Refund Approval Panel")

    try:
        resp = httpx.get(
            f"{API_BASE_URL}/admin/refunds",
            headers={"X-Admin-Token": admin_token},
            timeout=10.0,
        )
        if resp.status_code == 200:
            st.session_state.admin_refunds = resp.json()
    except Exception as exc:
        st.error(f"Failed to load refunds: {exc}")
        return

    refunds = st.session_state.admin_refunds
    if not refunds:
        st.info("No refund requests found.")
        return

    pending = [r for r in refunds if r["status"] in ("PENDING_APPROVAL", "PENDING")]
    others = [r for r in refunds if r["status"] not in ("PENDING_APPROVAL", "PENDING")]

    st.subheader(f"Pending Approval ({len(pending)})")
    if not pending:
        st.caption("No pending refund requests.")
    for item in pending:
        with st.container(border=True):
            cols = st.columns([3, 1, 1])
            cols[0].markdown(
                f"**Refund #{item['id']}** | Order ID `{item['order_id']}` | "
                f"**₹{item['amount']}**  \nReason: {item['reason']}  \nStatus: `{item['status']}`"
            )
            if cols[1].button("Approve", key=f"app_{item['id']}", type="primary"):
                r = httpx.post(
                    f"{API_BASE_URL}/admin/refunds/{item['id']}/approve",
                    headers={"X-Admin-Token": admin_token, "X-Admin-User": admin_name},
                    json={"note": f"Approved by {admin_name}"},
                    timeout=15.0,
                )
                if r.status_code == 200:
                    st.success(f"Refund #{item['id']} {r.json()['status']}")
                    st.rerun()
                else:
                    st.error(r.text)
            if cols[2].button("Reject", key=f"rej_{item['id']}"):
                r = httpx.post(
                    f"{API_BASE_URL}/admin/refunds/{item['id']}/reject",
                    headers={"X-Admin-Token": admin_token, "X-Admin-User": admin_name},
                    json={"note": f"Rejected by {admin_name}"},
                    timeout=15.0,
                )
                if r.status_code == 200:
                    st.warning(f"Refund #{item['id']} {r.json()['status']}")
                    st.rerun()
                else:
                    st.error(r.text)

    st.divider()
    st.subheader(f"Processed & History ({len(others)})")
    for item in others:
        st.markdown(
            f"- **Refund #{item['id']}** | Order ID `{item['order_id']}` | "
            f"₹{item['amount']} | `{item['status']}` | Reason: {item['reason']}"
        )


_init_session()
if st.session_state.role == "customer" and st.session_state.customer:
    _render_customer_portal()
elif st.session_state.role == "admin" and st.session_state.admin_token:
    _render_admin_portal()
else:
    _render_login()
