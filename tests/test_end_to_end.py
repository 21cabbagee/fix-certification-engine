"""End-to-end pytest verification across FastAPI API, 56 certification suites, QuickFIX TCP, and PostgreSQL."""

from fastapi.testclient import TestClient

from api.app import app


def test_health_and_suites_catalog() -> None:
    with TestClient(app) as client:
        r = client.get("/api/health")
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "ok"
        assert body["quickfix_loaded"] is True
        assert body["postgres_connected"] is True
        assert body["total_certification_cases"] == 56

        s = client.get("/api/suites")
        assert s.status_code == 200
        assert s.json()["total_cases"] == 56


def test_interactive_session_equity_and_futures_lifecycle() -> None:
    with TestClient(app) as client:
        # 1. Reset & Logon FIX 4.4 Equity session
        client.post(
            "/api/sessions",
            json={
                "session_id": "PYTEST_EQ_44",
                "begin_string": "FIX.4.4",
                "client_comp_id": "PT_BUY",
                "venue_comp_id": "PT_NASDAQ",
                "counterparty_name": "Pytest NASDAQ",
                "reset": True,
            },
        )
        logon = client.post("/api/sessions/PYTEST_EQ_44/admin", json={"msg_type": "A", "reset_seq_num": True})
        assert logon.status_code == 200
        assert logon.json()["session_status"] == "ACTIVE"

        # 2. Send NewOrderSingle (35=D) Limit Buy AAPL
        nos = client.post(
            "/api/sessions/PYTEST_EQ_44/order",
            json={
                "action": "D",
                "cl_ord_id": "PT-EQ-1",
                "asset_class": "EQUITY",
                "symbol": "AAPL",
                "side": "1",
                "ord_type": "2",
                "order_qty": 100,
                "price": 185.00,
                "time_in_force": "0",
            },
        )
        assert nos.status_code == 200
        assert nos.json()["outbound"][0]["msg_type"] == "8"

        # 3. Partial fill 40 @ 185.00, then Cancel/Replace (35=G) qty -> 120, then Cancel (35=F)
        fill = client.post(
            "/api/sessions/PYTEST_EQ_44/fill",
            json={"cl_ord_id": "PT-EQ-1", "fill_qty": 40, "fill_px": 185.00},
        )
        assert fill.status_code == 200

        rep = client.post(
            "/api/sessions/PYTEST_EQ_44/order",
            json={
                "action": "G",
                "cl_ord_id": "PT-EQ-2",
                "orig_cl_ord_id": "PT-EQ-1",
                "asset_class": "EQUITY",
                "symbol": "AAPL",
                "side": "1",
                "ord_type": "2",
                "order_qty": 120,
                "price": 186.00,
            },
        )
        assert rep.status_code == 200
        assert rep.json()["outbound"][0]["msg_type"] == "8"

        cxl = client.post(
            "/api/sessions/PYTEST_EQ_44/order",
            json={
                "action": "F",
                "cl_ord_id": "PT-EQ-3",
                "orig_cl_ord_id": "PT-EQ-2",
                "asset_class": "EQUITY",
                "symbol": "AAPL",
                "side": "1",
                "order_qty": 120,
            },
        )
        assert cxl.status_code == 200
        assert cxl.json()["outbound"][0]["msg_type"] == "8"

        # 4. Verify PostgreSQL blotter & executions across ClOrdID chain
        orders = client.get("/api/audit/orders?session_id=PYTEST_EQ_44").json()
        assert len(orders) == 3
        assert len({o["order_id"] for o in orders}) == 1
        assert orders[0]["cl_ord_id"] == "PT-EQ-3"
        assert orders[0]["ord_status"] == "4"
        assert orders[0]["cum_qty"] == 40.0


def test_run_all_56_certification_suites_via_api() -> None:
    with TestClient(app) as client:
        res = client.post("/api/suites/run", json={})
        assert res.status_code == 200
        data = res.json()
        assert data["total_cases"] == 56
        assert data["passed_cases"] == 56
        assert data["failed_cases"] == 0

        # Verify persisted run in PostgreSQL
        runs = client.get("/api/audit/runs").json()
        assert any(r["run_id"] == data["run_id"] and r["passed_cases"] == 56 for r in runs)
