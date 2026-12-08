"""Master-key rotation (F-050): re-wrap every stored data key under the current TAXAI_MASTER_KEY.

Procedure:
1. Generate a new key:  python -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())"
2. Set TAXAI_MASTER_KEY=<new> and TAXAI_PREVIOUS_MASTER_KEYS=<old>; restart API and worker
   (new data uses the new key, old data still decrypts).
3. Run `python -m taxai.rekey` (add --dry-run to only count). It re-wraps stored files and every
   `*_enc` database column; payloads are not re-encrypted, only their 48-byte wrapped data keys.
4. When it reports `remaining: 0`, remove the old key from TAXAI_PREVIOUS_MASTER_KEYS and restart.
Runs as the owner role (no tenant context needed); it is idempotent and can be re-run after a failure.
"""
import argparse
import base64
import sys

from sqlalchemy import create_engine, text

from taxai import storage
from taxai.config import get_settings
from taxai.models import Base
from taxai.security import current_key_id, rewrap_blob


def _enc_columns() -> list[tuple[str, str]]:
    # integration models register their tables on import
    import taxai.integrations.models  # noqa: F401
    return [(t.name, c.name) for t in Base.metadata.sorted_tables for c in t.columns if c.name.endswith("_enc")]


def rekey_database(conn, dry_run: bool) -> dict:
    out = {"rewrapped": 0, "current": 0}
    for table, col in _enc_columns():
        rows = conn.execute(text(f'SELECT ctid::text AS rid, "{col}" AS v FROM "{table}" WHERE "{col}" IS NOT NULL')).all()
        for rid, value in rows:
            new = rewrap_blob(base64.b64decode(value))
            if new is None:
                out["current"] += 1
                continue
            out["rewrapped"] += 1
            if not dry_run:
                conn.execute(text(f'UPDATE "{table}" SET "{col}" = :v WHERE ctid = CAST(:rid AS tid)'),
                             {"v": base64.b64encode(new).decode(), "rid": rid})
    return out


def _objects(st):
    if isinstance(st, storage.LocalStore):
        for p in sorted(st.root.rglob("*")):
            if p.is_file():
                yield p.relative_to(st.root).as_posix(), p.read_bytes, p.write_bytes
    else:  # S3Store
        pages = st.s3.get_paginator("list_objects_v2").paginate(Bucket=st.bucket)
        for page in pages:
            for o in page.get("Contents", []):
                key = o["Key"]
                yield (key, lambda k=key: st.s3.get_object(Bucket=st.bucket, Key=k)["Body"].read(),
                       lambda b, k=key: st.s3.put_object(Bucket=st.bucket, Key=k, Body=b, **st.extra))


def rekey_storage(dry_run: bool) -> dict:
    out = {"rewrapped": 0, "current": 0, "skipped": 0}
    for _key, read, write in _objects(storage.store()):
        blob = read()
        if blob[:4] not in (b"TXE1", b"TXE2"):
            out["skipped"] += 1  # not one of our encrypted objects
            continue
        new = rewrap_blob(blob)
        if new is None:
            out["current"] += 1
            continue
        out["rewrapped"] += 1
        if not dry_run:
            write(new)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true", help="only count what would be re-wrapped")
    args = ap.parse_args(argv)
    engine = create_engine(get_settings().owner_database_url)
    with engine.begin() as conn:
        db = rekey_database(conn, args.dry_run)
    files = rekey_storage(args.dry_run)
    remaining = (db["rewrapped"] + files["rewrapped"]) if args.dry_run else 0
    print(f"current key id {current_key_id()}  database: {db}  storage: {files}  "
          f"{'would re-wrap' if args.dry_run else 'remaining'}: {remaining}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
