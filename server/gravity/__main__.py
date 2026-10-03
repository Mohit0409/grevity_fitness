from __future__ import annotations

import argparse
import getpass
import json
import logging
import signal
from pathlib import Path
from threading import Thread

from .admin import (
    AdminConflict,
    AdminService,
    AdminUnavailable,
    AdminValidationError,
)
from .config import Settings
from .database import Database
from .delivery import NotificationDispatcher
from .membership import MembershipError, MembershipService, MembershipValidationError
from .notification import NotificationService
from .operations import BackupManager, OperationsError
from .runtime import RuntimeLease, RuntimeLeaseError
from .http import create_server
from .biometric_adms import GravityBiometricAdmsBridge, create_adms_server
from .enquiry import EnquiryService
from .logging_config import configure_logging
from .canary import run_provider_canaries
from .cutover import CutoverVerifier
from .launch import LaunchGate
from .smoke import run_smoke
from .stage3_batch import queue_armed_batch


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Gravity Fitness application server")
    parser.add_argument("--host", help="Override GRAVITY_HOST")
    parser.add_argument("--port", type=int, help="Override GRAVITY_PORT")
    parser.add_argument(
        "--enable-biometric-adms", action="store_true",
        help="Start the separate F09 ADMS/PUSH listener (disabled by default)",
    )
    parser.add_argument("--biometric-adms-host")
    parser.add_argument("--biometric-adms-port", type=int)
    parser.add_argument("--check-db", action="store_true", help="Apply migrations and check SQLite integrity")
    parser.add_argument("--root", type=Path, help="Repository root (primarily for tests/operations)")
    parser.add_argument("--bootstrap-owner", metavar="USERNAME", help="Create the first owner securely")
    parser.add_argument("--scan-notifications", type=int, metavar="DAYS", help="Create expiry reminders for a day window")
    parser.add_argument("--deliver-notifications", action="store_true", help="Attempt due notifications using configured adapters")
    operations = parser.add_mutually_exclusive_group()
    operations.add_argument("--create-backup", action="store_true", help="Create a verified online SQLite backup")
    operations.add_argument("--verify-backup", type=Path, metavar="ARCHIVE", help="Verify a Gravity backup archive")
    operations.add_argument("--recovery-drill", type=Path, metavar="ARCHIVE", help="Restore a backup into a temporary drill database and validate it")
    operations.add_argument("--restore-backup", type=Path, metavar="ARCHIVE", help="Restore the live database from a verified backup")
    operations.add_argument("--launch-check", action="store_true", help="Run the fail-closed production launch gate")
    operations.add_argument("--provider-canaries", action="store_true", help="Run read-only Firebase and Razorpay production canaries")
    operations.add_argument("--smoke", action="store_true", help="Run the public/private launch smoke suite")
    operations.add_argument("--cutover-check", action="store_true", help="Run launch gate, provider canaries, and public HTTPS smoke")
    operations.add_argument("--purge-expired-enquiries", action="store_true", help="Delete enquiry PII whose 180-day retention period has elapsed")
    operations.add_argument("--repair-date-only-membership", metavar="MEMBERSHIP_NUMBER", help="Repair a scheduled date-only membership period after exact-state validation")
    parser.add_argument("--repair-expected-start", type=int)
    parser.add_argument("--repair-expected-end", type=int)
    parser.add_argument("--repair-corrected-start", type=int)
    parser.add_argument("--repair-corrected-end", type=int)
    parser.add_argument("--confirm-membership-period-repair", action="store_true", help="Required confirmation for a live membership period repair")
    parser.add_argument("--smoke-base-url", help="Override APP_BASE_URL for smoke/cutover verification")
    parser.add_argument("--backup-label", default="manual", help="Label used when creating a backup")
    parser.add_argument("--confirm-live-restore", action="store_true", help="Required confirmation for replacing the live database")
    return parser


def _bootstrap_owner(settings: Settings, username: str) -> int:
    database = Database(settings.database_path, settings.migrations_dir)
    database.migrate()
    service = AdminService(database, settings)
    password = getpass.getpass("New Gravity owner password: ")
    confirmation = getpass.getpass("Confirm owner password: ")
    if password != confirmation:
        print("Owner passwords did not match.")
        return 2
    try:
        result = service.bootstrap_owner(username, password)
    except AdminUnavailable:
        print("Admin security is unavailable. Configure a strong SECRET_KEY first.")
        return 2
    except AdminValidationError as error:
        print("Owner bootstrap validation failed:", error.fields)
        return 2
    except AdminConflict:
        print("A Gravity owner already exists; bootstrap is disabled.")
        return 2

    print("Gravity Fitness owner created.")
    print("Store this TOTP and recovery data securely; it is shown only now.")
    print(f"TOTP secret: {result.totp_secret}")
    print(f"TOTP URI: {result.otpauth_uri}")
    print("Recovery codes:")
    for code in result.recovery_codes:
        print(f"  {code}")
    return 0


def _repair_date_only_membership(settings: Settings, args: argparse.Namespace) -> int:
    if not args.confirm_membership_period_repair:
        print("Membership period repair requires --confirm-membership-period-repair.")
        return 2
    required = (
        args.repair_expected_start,
        args.repair_expected_end,
        args.repair_corrected_start,
        args.repair_corrected_end,
    )
    if any(value is None for value in required):
        print("Membership period repair requires expected and corrected start/end timestamps.")
        return 2
    database = Database(settings.database_path, settings.migrations_dir)
    database.migrate()
    service = MembershipService(database)
    try:
        result = service.repair_date_only_period(
            args.repair_date_only_membership,
            expected_start=args.repair_expected_start,
            expected_end=args.repair_expected_end,
            corrected_start=args.repair_corrected_start,
            corrected_end=args.repair_corrected_end,
        )
    except MembershipValidationError as error:
        print(json.dumps({"ok": False, "fields": error.fields}, sort_keys=True))
        return 2
    except MembershipError as error:
        print(json.dumps({"ok": False, "error": str(error)}, sort_keys=True))
        return 2
    print(json.dumps({"ok": True, "membership": result}, sort_keys=True))
    return 0


def main() -> int:
    args = _parser().parse_args()
    settings = Settings.load(root_dir=args.root)
    if args.host or args.port is not None:
        settings = settings.with_network(host=args.host, port=args.port)

    if args.launch_check:
        report = LaunchGate(settings).report()
        print(json.dumps(report, sort_keys=True))
        return 0 if report["launchReady"] else 2

    if args.provider_canaries:
        report = run_provider_canaries(settings)
        print(json.dumps(report, sort_keys=True))
        return 0 if report["ok"] else 2

    if args.smoke:
        report = run_smoke(args.smoke_base_url or settings.app_base_url, require_https=settings.production)
        print(json.dumps(report, sort_keys=True))
        return 0 if report["ok"] else 2

    if args.cutover_check:
        report = CutoverVerifier(settings).report(args.smoke_base_url)
        print(json.dumps(report, sort_keys=True))
        return 0 if report["cutoverReady"] else 2

    settings.ensure_directories()
    configure_logging(settings)

    if args.bootstrap_owner:
        return _bootstrap_owner(settings, args.bootstrap_owner)

    if args.check_db:
        database = Database(settings.database_path, settings.migrations_dir)
        database.migrate()
        result = database.health()
        print(result)
        return 0 if result["database"] == "ok" else 1

    if args.repair_date_only_membership:
        return _repair_date_only_membership(settings, args)

    if args.create_backup or args.verify_backup or args.recovery_drill or args.restore_backup:
        manager = BackupManager(settings, Database(settings.database_path, settings.migrations_dir))
        try:
            if args.create_backup:
                result = manager.create_backup(args.backup_label)
            elif args.verify_backup:
                result = manager.verify_backup(args.verify_backup)
            elif args.recovery_drill:
                result = manager.recovery_drill(args.recovery_drill)
            else:
                if not args.confirm_live_restore:
                    print("Live restore requires --confirm-live-restore and a stopped Gravity server.")
                    return 2
                result = manager.restore_live(args.restore_backup)
        except OperationsError as error:
            print(f"Gravity operation failed: {error}")
            return 2
        print(json.dumps(result, sort_keys=True))
        return 0

    if args.purge_expired_enquiries:
        database = Database(settings.database_path, settings.migrations_dir)
        database.migrate()
        service = EnquiryService(database, settings, AdminService(database, settings))
        print({"expiredEnquiriesPurged": service.purge_expired()})
        return 0

    if args.scan_notifications is not None or args.deliver_notifications:
        database = Database(settings.database_path, settings.migrations_dir)
        database.migrate()
        memberships = MembershipService(database)
        notifications = NotificationService(database, memberships, settings)
        if args.scan_notifications is not None:
            print({"scan": notifications.scan_expiring(args.scan_notifications)})
        if args.deliver_notifications:
            result = NotificationDispatcher.from_settings(notifications, settings).process_due()
            print({"delivery": result})
            return 1 if result["failed"] else 0
        return 0

    server = create_server(settings)
    adms_server = None
    adms_thread = None
    adms_enabled = bool(args.enable_biometric_adms or settings.biometric_adms_enabled)
    adms_host = args.biometric_adms_host or settings.biometric_adms_host
    adms_port = settings.biometric_adms_port if args.biometric_adms_port is None else args.biometric_adms_port
    if adms_enabled and settings.production and adms_host != "127.0.0.1" and not settings.biometric_adms_allowed_ips:
        print("Gravity F09 ADMS startup blocked: LAN binding requires an explicit source-IP allowlist.")
        return 2

    logger = logging.getLogger("gravity.server")
    retired_commands = server.biometric_service.access_sync.retire_previous_runtime_commands()
    if retired_commands["exhausted"]:
        logger.warning(
            "biometric_stale_runtime_commands_retired",
            extra={"event_data": retired_commands},
        )

    def stop_server(_signum: int, _frame: object) -> None:
        logger.info("shutdown_requested")
        Thread(target=server.shutdown, daemon=True).start()
        if adms_server is not None:
            Thread(target=adms_server.shutdown, daemon=True).start()

    def serve_adms() -> None:
        try:
            if adms_server is not None:
                adms_server.serve_forever(poll_interval=0.25)
        except Exception:
            logger.exception("biometric_adms_listener_failed")
            Thread(target=server.shutdown, daemon=True).start()

    for signal_name in ("SIGINT", "SIGTERM"):
        if hasattr(signal, signal_name):
            signal.signal(getattr(signal, signal_name), stop_server)

    host, port = server.server_address[:2]
    logger.info("server_started", extra={"event_data": {"host": host, "port": port}})
    try:
        with RuntimeLease(settings):
            batch_result = queue_armed_batch(server.database, server.biometric_service, settings)
            if batch_result is not None:
                print(f"Gravity F09 Stage 3 batch queued: {batch_result['commandsQueued']} targets")
            if adms_enabled:
                bridge = GravityBiometricAdmsBridge(server.biometric_service)
                adms_server = create_adms_server(bridge, host=adms_host, port=adms_port)
                adms_thread = Thread(target=serve_adms, name="gravity-adms", daemon=True)
                adms_thread.start()
                if not adms_thread.is_alive():
                    raise RuntimeError("Gravity F09 ADMS listener failed to start")
            print(f"Gravity Fitness listening on http://{host}:{port}")
            if adms_server is not None:
                bound_host, bound_port = adms_server.server_address[:2]
                print(f"Gravity F09 ADMS listening on http://{bound_host}:{bound_port}")
                outbound_state = (
                    f"ARMED ({'batch' if settings.biometric_adms_batch_outbound_enabled else 'single'}, "
                    f"targets={len(settings.biometric_adms_real_outbound_pins)})"
                    if settings.biometric_adms_real_outbound_enabled else "disabled"
                )
                print("Gravity F09 real outbound: " + outbound_state)
            server.serve_forever(poll_interval=0.25)
    except RuntimeLeaseError as error:
        logger.error("runtime_lease_failed", extra={"event_data": {"error": str(error)}})
        print(f"Gravity startup failed: {error}")
        return 2
    except (OSError, RuntimeError) as error:
        logger.error("server_startup_failed", extra={"event_data": {"error": str(error)}})
        print(f"Gravity startup failed: {error}")
        return 2
    finally:
        server.server_close()
        if adms_server is not None:
            adms_server.shutdown()
            adms_server.server_close()
        if adms_thread is not None:
            adms_thread.join(timeout=2)
        logger.info("server_stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
