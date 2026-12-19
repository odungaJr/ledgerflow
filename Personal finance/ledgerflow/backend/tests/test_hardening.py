"""
Hardening from the Dec 2026 review: malformed IDs, upload limits, blocking
imports and schema ownership.
"""
import inspect
import io

import pytest
from fastapi.testclient import TestClient


# ── Malformed IDs return 404, not 500 ─────────────────────────────────────────

@pytest.mark.parametrize("method,path", [
    ("get", "/accounts/not-a-uuid"),
    ("patch", "/accounts/not-a-uuid"),
    ("delete", "/accounts/not-a-uuid"),
    ("patch", "/budgets/not-a-uuid"),
    ("delete", "/budgets/not-a-uuid"),
    ("patch", "/categories/not-a-uuid"),
    ("delete", "/categories/not-a-uuid"),
    ("patch", "/income/not-a-uuid"),
    ("delete", "/income/not-a-uuid"),
    ("patch", "/assets/not-a-uuid"),
    ("get", "/assets/not-a-uuid/history"),
    ("delete", "/liabilities/not-a-uuid"),
    ("get", "/liabilities/not-a-uuid/history"),
    ("patch", "/transactions/not-a-uuid"),
    ("delete", "/transactions/not-a-uuid"),
    ("get", "/transactions?account_id=not-a-uuid"),
])
def test_malformed_ids_return_404(client, method, path):
    kwargs = {"json": {}} if method == "patch" else {}
    resp = getattr(client, method)(path, **kwargs)
    assert resp.status_code == 404


def test_bulk_patch_with_a_malformed_id_returns_404(client, seed_categories):
    resp = client.patch("/transactions/bulk", json={"category_name": "Other", "transaction_ids": ["nope"]})
    assert resp.status_code == 404


# ── Upload limits ─────────────────────────────────────────────────────────────

def _account(client):
    return client.post("/accounts", json={"name": "Test", "bank": "Test Bank"}).json()["id"]


def test_oversized_csv_upload_is_refused(client, monkeypatch):
    from app.routers import transactions
    monkeypatch.setattr(transactions, "MAX_UPLOAD_BYTES", 1024)
    body = b"Date,Description,Debit,Credit\n" + b"01/01/2026,X,1,\n" * 200
    resp = client.post(
        "/transactions/import/csv",
        data={"account_id": _account(client), "auto_categorise": "false"},
        files={"file": ("big.csv", body, "text/csv")},
    )
    assert resp.status_code == 413


def test_pdf_over_the_page_limit_is_refused(client, monkeypatch):
    from reportlab.pdfgen import canvas
    from app.services import importer

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for i in range(3):
        c.drawString(72, 720, f"01/01/2026 Page {i} 1,000.00")
        c.showPage()
    c.save()

    monkeypatch.setattr(importer, "MAX_PDF_PAGES", 2)
    resp = client.post(
        "/transactions/import/pdf",
        data={"account_id": _account(client), "auto_categorise": "false"},
        files={"file": ("long.pdf", buf.getvalue(), "application/pdf")},
    )
    assert resp.status_code == 422
    assert "limit" in resp.json()["detail"]


# ── Imports don't block the event loop ────────────────────────────────────────

def test_import_handlers_run_in_the_threadpool():
    from app.routers import transactions
    # Plain `def` endpoints are run in FastAPI's threadpool; `async def` ones
    # with blocking DB/Ollama calls would stall every other request.
    assert not inspect.iscoroutinefunction(transactions.import_csv_file)
    assert not inspect.iscoroutinefunction(transactions.import_pdf_file)


# ── Schema comes from Alembic only ────────────────────────────────────────────

def test_startup_does_not_create_tables(monkeypatch):
    from app.core.database import Base
    from app.main import app

    def _boom(*args, **kwargs):
        raise AssertionError("create_all must not run at startup; use alembic upgrade head")

    monkeypatch.setattr(Base.metadata, "create_all", _boom)
    with TestClient(app):
        pass
