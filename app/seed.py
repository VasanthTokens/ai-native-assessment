import json
from pathlib import Path

from sqlalchemy.dialects.postgresql import insert as pg_insert

from .config import DATA_DIR
from .db import PolicyDocument, SessionLocal, init_db


def seed():
    init_db()
    path = Path(DATA_DIR) / "documents.json"
    docs = json.loads(path.read_text())
    with SessionLocal() as session:
        for d in docs:
            row = {
                "tenant_id": d["tenant_id"],
                "document_id": d["document_id"],
                "version": d["version"],
                "status": d["status"],
                "authority": d["authority"],
                "title": d.get("title"),
                "text": d["text"],
            }
            stmt = pg_insert(PolicyDocument).values(**row)
            stmt = stmt.on_conflict_do_update(
                index_elements=["tenant_id", "document_id", "version"],
                set_={"status": row["status"], "authority": row["authority"], "title": row["title"], "text": row["text"]},
            )
            session.execute(stmt)
        session.commit()
    print(f"seeded {len(docs)} documents (idempotent upsert)")


if __name__ == "__main__":
    seed()
