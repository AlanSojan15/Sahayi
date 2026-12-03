"""Human decisions on refund requests. The agent can only create a pending request; only this module (called from the staff console) decides it."""
from __future__ import annotations

from . import db


class AlreadyDecided(Exception):
    pass


def decide(con, approval_id: int, decision: str, note: str, is_owner: bool) -> dict:
    if decision not in ("approve", "reject"):
        raise ValueError("decision must be approve or reject")
    with db.transaction(con):
        row = db.one(con, "select * from approvals where id = ?", (approval_id,))
        if not row:
            raise LookupError("No such request.")
        if row["status"] != "pending":
            raise AlreadyDecided(f"Request #{approval_id} was already {row['status']}.")
        if row["needs_owner"] and not is_owner:
            raise PermissionError(f"Rs {row['amount']} is above the support limit. The owner must decide this one.")
        status = "approved" if decision == "approve" else "rejected"
        con.execute("update approvals set status = ?, decided_at = ?, decided_note = ? where id = ?", (status, db.now_iso(), note[:500], approval_id))
    return db.one(con, "select * from approvals where id = ?", (approval_id,))
