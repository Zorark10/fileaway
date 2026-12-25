"""Run the same cleanup as the API, without starting the web server."""
import logging
import os
import secrets


def main() -> int:
    # Never silently fall back to local SQLite or a default bucket prefix.
    if not (
        os.getenv("DATABASE_URL", "").startswith(("postgresql://", "postgres://", "postgresql+psycopg://"))
        and os.getenv("STORAGE_BACKEND") == "b2"
        and os.getenv("B2_UPLOAD_PREFIX", "").strip().strip("/")
        and os.getenv("ORPHAN_GRACE_SECONDS", "").strip()
    ):
        print("Missing production storage, database, prefix or grace period.")
        return 1

    # B2 configuration requires a signing key. This process never issues tokens.
    os.environ["UPLOAD_SIGNING_SECRET"] = secrets.token_urlsafe(32)
    from app.main import run_cleanup

    # Avoid exposing connection errors and object keys in public Actions logs.
    logging.disable(logging.CRITICAL)
    result = run_cleanup()
    for field in ("expired_removed", "expired_failed", "orphans_removed", "busy"):
        print(f"{field}={result.get(field, 0)}")
    if result.get("error") or result.get("busy"):
        print("Cleanup did not complete.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
