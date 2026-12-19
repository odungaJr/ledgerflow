"""
Transactions router
===================
Endpoints:
  POST /transactions/import/csv        – upload a CSV bank statement
  POST /transactions/import/pdf        – upload a PDF bank statement
  POST /transactions/categorise-pending – run AI categorisation on every
                                           currently-uncategorised transaction
  GET  /transactions                   – list transactions (filterable)
  GET  /transactions/{id}               – single transaction detail
  PATCH /transactions/{id}              – confirm/update category
  DELETE /transactions/all              – delete every transaction
  DELETE /transactions/{id}             – delete a single transaction
"""
import hashlib
import logging
import os
import uuid
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, Query
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import get_current_user
from app.core.database import get_db
from app.core.ids import parse_id
from app.models.models import Account, Category, ImportedStatement, Transaction, User
from app.services.importer import import_csv, import_pdf
from app.services.ai_engine import categorise_batch

router = APIRouter(prefix="/transactions", tags=["Transactions"])
logger = logging.getLogger(__name__)

# Statement uploads are capped here and again at the proxy (Caddyfile).
MAX_UPLOAD_BYTES = int(float(os.getenv("MAX_UPLOAD_MB", "10")) * 1024 * 1024)


def _read_upload(file: UploadFile) -> bytes:
    """Read at most MAX_UPLOAD_BYTES; anything larger is refused with 413."""
    contents = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(contents) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"File is too large (limit {MAX_UPLOAD_BYTES // (1024 * 1024)} MB)")
    return contents


# ── Pydantic schemas ───────────────────────────────────────────────────────────

class TransactionOut(BaseModel):
    id:            str
    account_id:    str
    date:          date
    description:   str
    amount:        float
    type:          str
    balance_after: Optional[float]
    category:      Optional[str]
    ai_confidence: Optional[float]
    is_confirmed:  bool
    notes:         Optional[str]

    class Config:
        from_attributes = True


class TransactionPatch(BaseModel):
    category_name: Optional[str] = None
    notes:         Optional[str] = None
    is_confirmed:  Optional[bool] = None


class TransactionBulkPatch(BaseModel):
    transaction_ids: list[str]
    category_name:   str


# ── Import helpers ─────────────────────────────────────────────────────────────

def _persist_transactions(raw_rows: list[dict], user_id: uuid.UUID, db: Session) -> tuple[int, int]:
    """
    Bulk-insert raw transaction rows, skipping duplicates (scoped to this
    user — two different users can import statements that happen to produce
    the same fingerprint without colliding). Returns (inserted_count, skipped_count).
    """
    inserted = skipped = 0
    for row in raw_rows:
        existing = (
            db.query(Transaction)
            .filter_by(fingerprint=row["fingerprint"], user_id=user_id)
            .first()
        )
        if existing:
            skipped += 1
            continue

        txn = Transaction(
            id           = uuid.uuid4(),
            user_id      = user_id,
            account_id   = uuid.UUID(row["account_id"]),
            date         = row["date"],
            description  = row["description"],
            amount       = row["amount"],
            type         = row["type"],
            balance_after= row["balance_after"],
            fingerprint  = row["fingerprint"],
        )
        try:
            # SAVEPOINT so a failed row only rolls back itself, not the whole batch.
            with db.begin_nested():
                db.add(txn)
        except IntegrityError:
            # Duplicate fingerprint within this same batch (or a concurrent import) — skip it.
            skipped += 1
            continue
        inserted += 1

    db.commit()
    return inserted, skipped


def _categorise_transactions(txns: list[Transaction], user_id: uuid.UUID, db: Session) -> Optional[int]:
    """
    Call the AI engine on the given transactions and write category +
    confidence back to the DB. Transactions that already have a category
    are left untouched.

    Returns the number of transactions categorised, or None if AI
    categorisation didn't actually happen — either the call itself failed
    (e.g. Ollama isn't running) or it ran but returned nothing usable for
    any of the given transactions (a small local model occasionally replies
    with something that doesn't match what was asked for). Either way the
    transactions themselves are already persisted by this point, so this
    must not fail the caller's request — callers report it as "categorised:
    false" / "ai_available: false" so the user knows to retry rather than
    being told it worked when nothing actually changed.
    """
    payload = [
        {"id": str(t.id), "description": t.description, "amount": str(t.amount), "type": t.type.value}
        for t in txns if t.category_id is None
    ]
    if not payload:
        return 0

    try:
        suggestions = categorise_batch(payload)
    except Exception:
        logger.exception("AI categorisation failed; transactions remain uncategorised")
        return None

    if not suggestions:
        logger.warning("AI categorisation returned nothing usable for %d transaction(s)", len(payload))
        return None

    # Build a name→id lookup for this user's own categories
    categories = {c.name: c for c in db.query(Category).filter(Category.user_id == user_id).all()}

    txn_map = {str(t.id): t for t in txns}
    updated = 0
    for suggestion in suggestions:
        txn = txn_map.get(suggestion["transaction_id"])
        if txn is None:
            continue
        cat = categories.get(suggestion["category"]) or categories.get("Other")
        txn.category_id    = cat.id if cat else None
        txn.ai_category    = suggestion["category"]
        txn.ai_confidence  = suggestion["confidence"]
        txn.is_confirmed   = False
        updated += 1

    db.commit()
    return updated


def _run_ai_categorisation(raw_rows: list[dict], user_id: uuid.UUID, db: Session) -> bool:
    """
    Same as _categorise_transactions, scoped to the rows from one import
    batch (matched back up via fingerprint). Returns True if categorisation
    ran (or there was nothing to categorise), False if the AI service failed.
    """
    fingerprints = [r["fingerprint"] for r in raw_rows]
    txns = (
        db.query(Transaction)
        .filter(Transaction.fingerprint.in_(fingerprints), Transaction.user_id == user_id)
        .all()
    )
    return _categorise_transactions(txns, user_id, db) is not None


def _get_owned_account(account_id: str, user_id: uuid.UUID, db: Session) -> Account:
    account = db.query(Account).filter(Account.id == parse_id(account_id), Account.user_id == user_id).first()
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")
    return account


def _find_duplicate_statement(account_id: str, file_hash: str, db: Session) -> Optional[ImportedStatement]:
    """Has this exact file already been imported into this account? Distinct
    from per-row fingerprint dedupe — this catches the whole-file re-upload
    case up front, before spending time parsing it again."""
    return (
        db.query(ImportedStatement)
        .filter(ImportedStatement.account_id == parse_id(account_id), ImportedStatement.file_hash == file_hash)
        .first()
    )


def _record_imported_statement(
    account_id: str, user_id: uuid.UUID, file_hash: str, filename: str, transaction_count: int, db: Session,
) -> None:
    db.add(ImportedStatement(
        id                = uuid.uuid4(),
        user_id           = user_id,
        account_id        = uuid.UUID(account_id),
        file_hash         = file_hash,
        filename          = filename,
        transaction_count = transaction_count,
    ))
    db.commit()


# ── Endpoints ──────────────────────────────────────────────────────────────────

@router.post("/import/csv", summary="Import transactions from a CSV bank statement")
def import_csv_file(
    account_id: str = Form(...),
    file:       UploadFile = File(...),
    auto_categorise: bool = Form(True),
    user:       User = Depends(get_current_user),
    db:         Session = Depends(get_db),
):
    _get_owned_account(account_id, user.id, db)

    contents = _read_upload(file)
    file_hash = hashlib.sha256(contents).hexdigest()
    if _find_duplicate_statement(account_id, file_hash, db):
        return {
            "inserted": 0, "skipped": 0, "total_parsed": 0, "categorised": False,
            "duplicate_statement": True,
        }

    try:
        rows = import_csv(contents, account_id)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))

    inserted, skipped = _persist_transactions(rows, user.id, db)
    categorised = _run_ai_categorisation(rows, user.id, db) if auto_categorise else False
    _record_imported_statement(account_id, user.id, file_hash, file.filename or "statement.csv", len(rows), db)

    return {
        "inserted": inserted,
        "skipped": skipped,
        "total_parsed": len(rows),
        "categorised": categorised,
        "duplicate_statement": False,
    }


@router.post("/import/pdf", summary="Import transactions from a PDF bank statement")
def import_pdf_file(
    account_id: str = Form(...),
    file:       UploadFile = File(...),
    auto_categorise: bool = Form(True),
    user:       User = Depends(get_current_user),
    db:         Session = Depends(get_db),
):
    _get_owned_account(account_id, user.id, db)

    contents = _read_upload(file)
    file_hash = hashlib.sha256(contents).hexdigest()
    if _find_duplicate_statement(account_id, file_hash, db):
        return {
            "inserted": 0, "skipped": 0, "total_parsed": 0, "categorised": False,
            "duplicate_statement": True,
        }

    try:
        rows = import_pdf(contents, account_id)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    if not rows:
        raise HTTPException(status_code=422, detail="No transactions could be extracted from this PDF.")

    inserted, skipped = _persist_transactions(rows, user.id, db)
    categorised = _run_ai_categorisation(rows, user.id, db) if auto_categorise else False
    _record_imported_statement(account_id, user.id, file_hash, file.filename or "statement.pdf", len(rows), db)

    return {
        "inserted": inserted,
        "skipped": skipped,
        "total_parsed": len(rows),
        "categorised": categorised,
        "duplicate_statement": False,
    }


@router.post("/categorise-pending", summary="Run AI categorisation on every currently-uncategorised transaction")
def categorise_pending_transactions(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    txns = (
        db.query(Transaction)
        .filter(Transaction.user_id == user.id, Transaction.category_id.is_(None))
        .all()
    )
    if not txns:
        return {"scanned": 0, "categorised": 0, "ai_available": True}

    updated = _categorise_transactions(txns, user.id, db)
    return {
        "scanned":      len(txns),
        "categorised":  updated or 0,
        "ai_available": updated is not None,
    }


@router.get("", response_model=list[TransactionOut], summary="List transactions")
def list_transactions(
    account_id: Optional[str]  = Query(None),
    category:   Optional[str]  = Query(None),
    from_date:  Optional[date] = Query(None),
    to_date:    Optional[date] = Query(None),
    txn_type:   Optional[str]  = Query(None, description="debit | credit"),
    search:     Optional[str]  = Query(None, description="substring match on description"),
    limit:      int = Query(100, le=500),
    offset:     int = Query(0),
    user:       User = Depends(get_current_user),
    db:         Session = Depends(get_db),
):
    q = db.query(Transaction).filter(Transaction.user_id == user.id)
    if account_id:
        q = q.filter(Transaction.account_id == parse_id(account_id))
    if category:
        cat = db.query(Category).filter(Category.user_id == user.id, Category.name.ilike(f"%{category}%")).first()
        if cat:
            q = q.filter(Transaction.category_id == cat.id)
    if from_date:
        q = q.filter(Transaction.date >= from_date)
    if to_date:
        q = q.filter(Transaction.date <= to_date)
    if txn_type:
        q = q.filter(Transaction.type == txn_type)
    if search:
        q = q.filter(Transaction.description.ilike(f"%{search}%"))

    txns = q.order_by(Transaction.date.desc()).offset(offset).limit(limit).all()

    return [
        TransactionOut(
            id            = str(t.id),
            account_id    = str(t.account_id),
            date          = t.date,
            description   = t.description,
            amount        = float(t.amount),
            type          = t.type.value,
            balance_after = float(t.balance_after) if t.balance_after else None,
            category      = t.category.name if t.category else None,
            ai_confidence = float(t.ai_confidence) if t.ai_confidence else None,
            is_confirmed  = t.is_confirmed,
            notes         = t.notes,
        )
        for t in txns
    ]


@router.patch("/bulk", summary="Apply a category to multiple transactions at once")
def bulk_patch_transactions(
    body: TransactionBulkPatch, user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    cat = db.query(Category).filter(Category.user_id == user.id, Category.name == body.category_name).first()
    if not cat:
        raise HTTPException(status_code=404, detail=f"Category '{body.category_name}' not found")

    ids = [parse_id(tid) for tid in body.transaction_ids]
    updated = (
        db.query(Transaction)
        .filter(Transaction.id.in_(ids), Transaction.user_id == user.id)
        .update({"category_id": cat.id, "is_confirmed": True}, synchronize_session=False)
    )
    db.commit()
    return {"updated": updated}


@router.patch("/{txn_id}", summary="Confirm or update a transaction's category")
def patch_transaction(
    txn_id: str,
    body:   TransactionPatch,
    user:   User = Depends(get_current_user),
    db:     Session = Depends(get_db),
):
    txn = db.query(Transaction).filter(Transaction.id == parse_id(txn_id), Transaction.user_id == user.id).first()
    if not txn:
        raise HTTPException(status_code=404, detail="Transaction not found")

    if body.category_name is not None:
        cat = db.query(Category).filter(Category.user_id == user.id, Category.name == body.category_name).first()
        if not cat:
            raise HTTPException(status_code=404, detail=f"Category '{body.category_name}' not found")
        txn.category_id = cat.id

    if body.notes is not None:
        txn.notes = body.notes

    if body.is_confirmed is not None:
        txn.is_confirmed = body.is_confirmed

    db.commit()
    db.refresh(txn)
    return {"status": "updated", "id": txn_id}


@router.delete("/all", summary="Delete every transaction")
def delete_all_transactions(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    deleted = db.query(Transaction).filter(Transaction.user_id == user.id).delete()
    # Also forget which statement files were already imported — otherwise a
    # full wipe followed by re-uploading the same file would still get
    # rejected as a duplicate, even though nothing from it exists anymore.
    db.query(ImportedStatement).filter(ImportedStatement.user_id == user.id).delete()
    db.commit()
    return {"deleted": deleted}


@router.delete("/{txn_id}", summary="Remove a transaction")
def delete_transaction(txn_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    txn = db.query(Transaction).filter(Transaction.id == parse_id(txn_id), Transaction.user_id == user.id).first()
    if not txn:
        raise HTTPException(status_code=404, detail="Transaction not found")
    db.delete(txn)
    db.commit()
    return {"status": "deleted", "id": txn_id}
