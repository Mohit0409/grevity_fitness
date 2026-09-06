from __future__ import annotations

import argparse
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server.gravity.config import Settings
from server.gravity.database import Database
from server.gravity.easygymfit_import import EasyGymFitBundle, EasyGymFitImporter

LIVE_CONFIRM = "APPLY_EASYGYMFIT_LIVE"


def file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def settings_for(database_path: Path) -> Settings:
    runtime = database_path.parent
    values = {
        "GRAVITY_DATA_DIR": str(runtime),
        "GRAVITY_LOG_DIR": str(runtime / "migration-logs"),
        "GRAVITY_BACKUP_DIR": str(runtime / "migration-backups"),
        "GRAVITY_BIOMETRIC_ADMS_ENABLED": "true",
        "GRAVITY_BIOMETRIC_ADMS_HOST": "127.0.0.1",
        "GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_ENABLED": "false",
    }
    loaded = Settings.load(root_dir=ROOT, environ=values)
    return replace(loaded, database_path=database_path.resolve())


def clone_sqlite(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(f"file:{source.resolve()}?mode=ro", uri=True) as src:
        with sqlite3.connect(destination) as dst:
            src.backup(dst)


def load_reconciliation(path: Path) -> tuple[dict[str, str], set[str]]:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    reconcile = payload.get("reconcile") or {}
    preserve = payload.get("preserve") or []
    if not isinstance(reconcile, dict) or not isinstance(preserve, list):
        raise ValueError("reconciliation JSON must contain object 'reconcile' and list 'preserve'")
    return {str(k): str(v) for k, v in reconcile.items()}, {str(v) for v in preserve}


def database_snapshot(database: Database) -> dict[str, object]:
    with database.session() as connection:
        return {
            "customers": int(connection.execute("SELECT COUNT(*) FROM customers").fetchone()[0]),
            "commands": int(connection.execute("SELECT COUNT(*) FROM biometric_access_commands").fetchone()[0]),
            "openCommands": int(connection.execute(
                "SELECT COUNT(*) FROM biometric_access_commands WHERE state IN ('pending','delivered')"
            ).fetchone()[0]),
            "migrations": int(connection.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0]),
            "integrity": str(connection.execute("PRAGMA integrity_check").fetchone()[0]),
            "foreignKeyViolations": len(connection.execute("PRAGMA foreign_key_check").fetchall()),
        }


def execute(target_db: Path, bundle_dir: Path, reconciliation: Path) -> dict[str, object]:
    settings = settings_for(target_db)
    database = Database(target_db, settings.migrations_dir)
    applied_migrations = database.migrate()
    bundle = EasyGymFitBundle.load(bundle_dir)
    reconcile, preserve = load_reconciliation(reconciliation)
    importer = EasyGymFitImporter(database, settings, bundle)
    before = database_snapshot(database)
    result = importer.apply(
        reconciliation_by_pin=reconcile,
        preserve_existing_customer_ids=preserve,
    )
    after = database_snapshot(database)
    return {
        "bundlePlan": importer.plan(),
        "appliedMigrations": applied_migrations,
        "before": before,
        "result": result,
        "after": after,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Fail-closed EasyGymFit -> Gravity migration runner")
    parser.add_argument("--bundle-dir", type=Path, required=True)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--reconciliation", type=Path, required=True)
    parser.add_argument("--apply", action="store_true", help="Apply to the supplied database instead of a temporary clone")
    parser.add_argument("--confirm", default="")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()

    bundle_dir = args.bundle_dir.resolve()
    database_path = args.database.resolve()
    reconciliation = args.reconciliation.resolve()
    if not bundle_dir.is_dir():
        parser.error(f"bundle directory does not exist: {bundle_dir}")
    if not database_path.is_file():
        parser.error(f"database does not exist: {database_path}")
    if not reconciliation.is_file():
        parser.error(f"reconciliation file does not exist: {reconciliation}")

    original_sha = file_sha256(database_path)
    if args.apply:
        if args.confirm != LIVE_CONFIRM:
            parser.error(f"live apply requires --confirm {LIVE_CONFIRM}")
        report = execute(database_path, bundle_dir, reconciliation)
        report["mode"] = "live-apply"
        report["databaseBeforeSha256"] = original_sha
        report["databaseAfterSha256"] = file_sha256(database_path)
    else:
        with TemporaryDirectory(prefix="gravity-easygymfit-dryrun-") as temporary:
            clone_path = Path(temporary) / "gravity.sqlite3"
            clone_sqlite(database_path, clone_path)
            report = execute(clone_path, bundle_dir, reconciliation)
            report["mode"] = "dry-run"
            report["sourceDatabaseSha256"] = original_sha
            report["dryRunDatabaseSha256"] = file_sha256(clone_path)
        if file_sha256(database_path) != original_sha:
            raise RuntimeError("dry-run source database changed unexpectedly")

    text = json.dumps(report, indent=2, sort_keys=True)
    print(text)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
