"""Paid AI diet plans: Rs.100 orders, Razorpay verification, generation and administration.

Buyers do not log in. Each order gets a private access token that is shown once, kept in
the buyer's browser and private link, and stored here only as a keyed hash.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from hmac import compare_digest, new as hmac_new
from pathlib import Path
from typing import Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4
import base64
import csv
import io
import json
import logging
import re
import secrets
import threading
import time

from cryptography.fernet import Fernet, InvalidToken

from .admin import AdminForbidden, AdminService, AdminSessionIdentity
from .config import Settings
from .database import Database
from .diet_ai import (
    BCA_VALUE_KEYS,
    AnthropicBcaReader,
    AnthropicDietGenerator,
    AnthropicPlanTranslator,
    BcaReader,
    DietAIError,
    DietPlanGenerator,
    PlanTranslator,
    build_request,
    map_plan_text,
    plan_texts,
    translation_problem,
)
from .diet_nutrition import (
    GYMS,
    BCA_DATE,
    BCA_FIELDS,
    DIET_LABELS,
    GOAL_LABELS,
    PLAN_KINDS,
    REVIEW_REASON_LABELS,
    DietInputError,
    PlanValidationError,
    assemble_plan,
    compute_targets,
    normalize_plan,
    review_reasons,
    validate_input,
    validate_week,
)
from .diet_pdf import Brand, render_plan_pdf
from .payment import PaymentUnavailable, PaymentVerificationError, RazorpayProvider


LOGGER = logging.getLogger("gravity.diet_plan")

PRICE_PAISE = int(PLAN_KINDS["weekly"]["pricePaise"])  # type: ignore[arg-type]
BCA_IMAGE_MAX_BYTES = 3 * 1024 * 1024
BCA_MEDIA_TYPES = {b"\xff\xd8\xff": "image/jpeg", b"\x89PNG\r\n\x1a\n": "image/png"}
TRANSLATION_CHUNK = 220
CURRENCY = "INR"
REFERENCE_PREFIX = "GF-DP"
BRAND_ACCENT = (0.722, 1.000, 0.173)
BRAND_DARK = (0.035, 0.043, 0.059)
LOGO_PATH = Path(__file__).resolve().parent / "brand" / "diet-logo.png"
NFS_LOGO_PATH = Path(__file__).resolve().parent / "brand" / "diet-logo-nfs.png"
# name, phone, accent, dark, logo, gym website (None = use the configured owner phone / Gravity values)
GYM_BRANDS = {
    "gravity": ("Gravity Fitness", None, (0.722, 1.000, 0.173), (0.035, 0.043, 0.059), LOGO_PATH, "https://gravityfitnessnmh.com"),
    "nfs": ("Need For Strength", "+919179576844", (0.910, 0.380, 0.176), (0.102, 0.102, 0.102), NFS_LOGO_PATH, "https://nfsnmh.com"),
    "mj44": ("MadeByMJ44", "+918963942394", (0.827, 0.659, 0.361), (0.016, 0.035, 0.055), None, "https://madebymj44.com"),
}
PLAN_PAGE_PATH = "/pages/ai-diet-plan.html"
PLANNER_PAGE_PATH = "/pages/diet-planner.html"
STAFF_PASS_TTL_SECONDS = 12 * 60 * 60
CSRF_COOKIE = "gravity_diet_csrf"
CSRF_TTL_SECONDS = 30 * 60
PLAN_RETENTION_SECONDS = 365 * 24 * 60 * 60
REVIEW_RETENTION_SECONDS = 180 * 24 * 60 * 60
GENERATION_LEASE_SECONDS = 600
MAX_AUTOMATIC_ATTEMPTS = 3
MAX_BUYER_ATTEMPTS = 6
RETRY_DELAY_SECONDS = 45
TRANSLATION_LEASE_SECONDS = 15 * 60
MAX_TRANSLATION_ATTEMPTS = 3
PROVIDER_ID = re.compile(r"^[A-Za-z0-9_\-]{6,100}$")
TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_\-]{40,64}$")
IDEMPOTENCY_PATTERN = re.compile(r"^[A-Za-z0-9_\-]{16,100}$")
IST = timezone(timedelta(hours=5, minutes=30))
PAID_STATUSES = ("paid", "generating", "ready", "generation_failed")
FRIENDLY_ERRORS = {
    "ai_not_configured": "Plan generation is not switched on yet. The gym has been notified.",
    "ai_refusal": "The plan could not be generated automatically. The gym will contact you.",
    "plan_validation_failed": "The draft plan did not pass our diet checks. Please retry.",
}


class DietPlanError(Exception):
    pass


class DietPlanUnavailable(DietPlanError):
    pass


class DietPlanNotFound(DietPlanError):
    pass


class DietPlanConflict(DietPlanError):
    pass


class DietPlanCsrfInvalid(DietPlanError):
    pass


class DietPlanVerificationError(DietPlanError, PaymentVerificationError):
    pass


class DietPlanRateLimited(DietPlanError):
    def __init__(self, retry_after: int) -> None:
        super().__init__("Diet plan request rate exceeded")
        self.retry_after = retry_after


@dataclass(frozen=True)
class CsrfIssue:
    token: str
    expires_at: int


class RazorpayDietGateway:
    """Order creation plus the payment lookups the membership checkout does not need."""

    base = "https://api.razorpay.com/v1"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._orders = RazorpayProvider(settings)

    @property
    def configured(self) -> bool:
        return self._orders.configured

    def create_order(self, *, amount_paise: int, currency: str, receipt: str, notes: dict[str, str]) -> dict[str, object]:
        return self._orders.create_order(amount_paise=amount_paise, currency=currency, receipt=receipt, notes=notes)

    def _call(self, method: str, path: str, body: dict[str, object] | None = None) -> dict[str, object]:
        token = base64.b64encode(
            f"{self.settings.razorpay_key_id}:{self.settings.razorpay_key_secret}".encode("utf-8")
        ).decode("ascii")
        request = Request(
            self.base + path,
            data=json.dumps(body).encode("utf-8") if body is not None else None,
            method=method,
            headers={"Authorization": f"Basic {token}", "Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=6) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as error:
            raise PaymentUnavailable(f"Razorpay request failed: HTTP {error.code}") from error
        except (URLError, TimeoutError, OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise PaymentUnavailable("Razorpay request failed") from error

    def fetch_payment(self, payment_id: str) -> dict[str, object]:
        return self._call("GET", f"/payments/{payment_id}")

    def order_payments(self, order_id: str) -> list[dict[str, object]]:
        items = self._call("GET", f"/orders/{order_id}/payments").get("items")
        return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []

    def capture(self, payment_id: str, amount_paise: int, currency: str) -> dict[str, object]:
        return self._call("POST", f"/payments/{payment_id}/capture", {"amount": amount_paise, "currency": currency})


class DietPlanService:
    def __init__(
        self,
        database: Database,
        settings: Settings,
        admin_service: AdminService,
        *,
        gateway: RazorpayDietGateway | None = None,
        generator: DietPlanGenerator | None = None,
        translator: PlanTranslator | None = None,
        bca_reader: BcaReader | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.database = database
        self.settings = settings
        self.admin_service = admin_service
        self.gateway = gateway or RazorpayDietGateway(settings)
        self.generator: DietPlanGenerator = generator or AnthropicDietGenerator(
            settings.anthropic_api_key, settings.diet_ai_model, settings.diet_ai_effort
        )
        self.translator: PlanTranslator = translator or AnthropicPlanTranslator(
            settings.anthropic_api_key, settings.diet_translate_model, "low"
        )
        self.bca_reader: BcaReader = bca_reader or AnthropicBcaReader(settings.anthropic_api_key, settings.diet_bca_model)
        self.clock = clock
        configured = settings.secret_key.encode("utf-8")
        self._key = configured if len(configured) >= 32 else secrets.token_bytes(32)
        self._fernet = Fernet(base64.urlsafe_b64encode(hmac_new(self._key, b"diet-plan-data-v1", "sha256").digest()))
        self._slots = threading.BoundedSemaphore(2)
        # Tests run generation in the calling thread and without delayed retries.
        self.run_inline = False
        self.retry_delay: float | None = RETRY_DELAY_SECONDS

    # ----- helpers -----------------------------------------------------------------

    def _now(self) -> int:
        return int(self.clock())

    def _hash(self, scope: str, value: str) -> str:
        return hmac_new(self._key, f"{scope}\0{value}".encode("utf-8"), "sha256").hexdigest()

    def _encrypt(self, value: object) -> str:
        return self._fernet.encrypt(json.dumps(value, separators=(",", ":"), sort_keys=True).encode("utf-8")).decode("ascii")

    def _decrypt(self, value: str | None) -> object:
        if not value:
            return None
        try:
            return json.loads(self._fernet.decrypt(value.encode("ascii")).decode("utf-8"))
        except (InvalidToken, ValueError):
            return None

    def _gym(self, gym: object) -> dict[str, object]:
        key = str(gym) if gym in GYMS else "gravity"
        name, phone, accent, dark, logo, website = GYM_BRANDS[key]
        if phone is None:
            phone = self.settings.owner_phone if key == "gravity" else ""
        page = self.settings.diet_plan_page_url.rstrip("/") + ("" if key == "mj44" else f"/{key}")
        return {"key": key, "name": name, "phone": phone, "accent": accent, "dark": dark, "logo": logo, "website": website, "page": page}

    def _site_url(self, path: str) -> str:
        return f"{(self.settings.diet_public_site_url or self.settings.app_base_url).rstrip('/')}{path}"

    @staticmethod
    def _b64(value: bytes) -> str:
        return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")

    @property
    def available(self) -> bool:
        return bool(self.settings.diet_plan_enabled and self.gateway.configured and self.generator.configured)

    def public_config(self) -> dict[str, object]:
        return {
            "enabled": self.available,
            "pricePaise": PRICE_PAISE,
            "plans": [
                {"kind": kind, "pricePaise": details["pricePaise"], "weeks": details["weeks"], "label": details["label"]}
                for kind, details in PLAN_KINDS.items()
            ],
            "bcaUpload": self.available and self.bca_reader.configured,
            "currency": CURRENCY,
            "businessName": self.settings.business_name,
            "gyms": {key: {"name": self._gym(key)["name"], "phone": self._gym(key)["phone"], "website": self._gym(key)["website"]} for key in GYMS},
            "mode": self.settings.razorpay_mode,
        }

    def _event(self, connection, order_id: str | None, key: str, event_type: str, actor: str, detail: Mapping[str, object] | None = None) -> None:
        connection.execute(
            "INSERT OR IGNORE INTO ai_diet_events(order_id,event_key,event_type,actor,detail_json,created_at) VALUES (?,?,?,?,?,?)",
            (order_id, key, event_type, actor, json.dumps(dict(detail or {}), separators=(",", ":"), sort_keys=True), self._now()),
        )

    def _consume(self, connection, scope: str, key_hash: str, *, window: int, limit: int) -> None:
        now = self._now()
        row = connection.execute(
            "SELECT window_started_at,request_count,blocked_until FROM ai_diet_rate_limits WHERE scope=? AND key_hash=?",
            (scope, key_hash),
        ).fetchone()
        if row and row["blocked_until"] and int(row["blocked_until"]) > now:
            raise DietPlanRateLimited(int(row["blocked_until"]) - now)
        started = int(row["window_started_at"]) if row else now
        count = int(row["request_count"]) if row else 0
        if now - started >= window:
            started, count = now, 0
        count += 1
        blocked = now + window if count > limit else None
        connection.execute(
            "INSERT INTO ai_diet_rate_limits(scope,key_hash,window_started_at,request_count,blocked_until) VALUES (?,?,?,?,?) "
            "ON CONFLICT(scope,key_hash) DO UPDATE SET window_started_at=excluded.window_started_at,"
            "request_count=excluded.request_count,blocked_until=excluded.blocked_until",
            (scope, key_hash, started, count, blocked),
        )
        if blocked:
            raise DietPlanRateLimited(window)

    def _limit(self, scope: str, value: str, *, window: int, limit: int) -> None:
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                self._consume(connection, scope, self._hash(scope, value), window=window, limit=limit)
            finally:
                connection.commit()

    # ----- anonymous CSRF ----------------------------------------------------------------

    def issue_csrf(self) -> CsrfIssue:
        now = self._now()
        payload = self._b64(json.dumps({"iat": now, "nonce": secrets.token_urlsafe(18)}, sort_keys=True).encode("utf-8"))
        signature = self._b64(hmac_new(self._key, f"diet-csrf\0{payload}".encode("ascii"), "sha256").digest())
        return CsrfIssue(f"{payload}.{signature}", now + CSRF_TTL_SECONDS)

    def verify_csrf(self, header: str | None, cookie: str | None) -> None:
        if not header or not cookie or not compare_digest(header, cookie):
            raise DietPlanCsrfInvalid("CSRF verification failed")
        try:
            payload, signature = header.split(".", 1)
            expected = self._b64(hmac_new(self._key, f"diet-csrf\0{payload}".encode("ascii"), "sha256").digest())
            if not compare_digest(signature, expected):
                raise ValueError("signature")
            decoded = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
            issued = int(decoded["iat"])
        except (ValueError, TypeError, KeyError, UnicodeError) as error:
            raise DietPlanCsrfInvalid("CSRF verification failed") from error
        now = self._now()
        if issued > now + 30 or now - issued > CSRF_TTL_SECONDS:
            raise DietPlanCsrfInvalid("CSRF verification failed")

    # ----- buyer views -------------------------------------------------------------------

    def _row(self, connection, order_id: str):
        row = connection.execute("SELECT * FROM ai_diet_orders WHERE id=?", (order_id,)).fetchone()
        if row is None:
            raise DietPlanNotFound("Diet plan order not found")
        return row

    def _row_by_token(self, token: str):
        if not TOKEN_PATTERN.fullmatch(token or ""):
            raise DietPlanNotFound("Diet plan order not found")
        with self.database.session() as connection:
            row = connection.execute(
                "SELECT * FROM ai_diet_orders WHERE access_token_hash=?",
                (self._hash("access", token),),
            ).fetchone()
        if row is None:
            raise DietPlanNotFound("Diet plan order not found")
        return row

    def _checkout(self, row, snapshot: Mapping[str, object] | None) -> dict[str, object] | None:
        if row["status"] not in {"awaiting_payment", "payment_failed"} or not row["provider_order_id"]:
            return None
        return {
            "keyId": self.settings.razorpay_key_id,
            "orderId": row["provider_order_id"],
            "amountPaise": int(row["amount_paise"]),
            "currency": row["currency"],
            "name": self._gym(row["gym"])["name"],
            "description": f"Personalised AI diet plan ({PLAN_KINDS[str(row['plan_kind'])]['label'].lower()})",
            "prefill": {"name": row["buyer_name"], "contact": row["buyer_phone_e164"]},
        }

    def _stored_plan(self, row) -> dict[str, object] | None:
        plan = self._decrypt(row["plan_encrypted"])
        return normalize_plan(plan) if isinstance(plan, dict) else None

    def _view(self, row) -> dict[str, object]:
        status = str(row["status"])
        weeks_total = int(PLAN_KINDS[str(row["plan_kind"])]["weeks"])  # type: ignore[arg-type]
        plan = None
        if status == "ready" or (status in {"generating", "generation_failed", "paid"} and int(row["weeks_done"] or 0) > 0):
            plan = self._stored_plan(row)
        error = str(row["last_error_code"] or "")
        gym = self._gym(row["gym"])
        return {
            "gym": gym["key"],
            "gymName": gym["name"],
            "gymPhone": gym["phone"],
            "gymWebsite": gym["website"],
            "planKind": row["plan_kind"],
            "planLabel": PLAN_KINDS[str(row["plan_kind"])]["label"],
            "bcaUsed": bool(row["bca_used"]),
            "progress": {"weeksDone": int(row["weeks_done"] or 0) if status != "ready" else weeks_total, "weeksTotal": weeks_total},
            "partial": status != "ready" and plan is not None,
            "reference": row["reference"],
            "status": status,
            "source": row["source"],
            "buyerName": row["buyer_name"],
            "goal": row["goal"],
            "goalLabel": GOAL_LABELS.get(str(row["goal"]), ""),
            "dietType": row["diet_type"],
            "dietLabel": DIET_LABELS.get(str(row["diet_type"]), ""),
            "amountPaise": int(row["amount_paise"]),
            "currency": row["currency"],
            "createdAt": int(row["created_at"]),
            "paidAt": row["paid_at"],
            "generatedAt": row["generated_at"],
            "targets": json.loads(row["targets_json"]),
            "plan": plan,
            "canRetry": status == "generation_failed" and int(row["generation_attempts"]) < MAX_BUYER_ATTEMPTS,
            "message": FRIENDLY_ERRORS.get(error, "Generation hit a temporary problem. Please retry.") if status == "generation_failed" else None,
            "checkout": self._checkout(row, None),
            "hindi": self._hindi_view(row),
        }

    # ----- ordering ---------------------------------------------------------------------

    def _access_token(self, idempotency_key: str) -> str:
        return self._b64(hmac_new(self._key, f"diet-access\0{idempotency_key}".encode("utf-8"), "sha256").digest())

    @staticmethod
    def _reference() -> str:
        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        return f"{REFERENCE_PREFIX}-" + "".join(secrets.choice(alphabet) for _ in range(6))

    def _fingerprint(self, snapshot: Mapping[str, object]) -> str:
        return sha256(json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

    def start(self, payload: Mapping[str, object], *, idempotency_key: str, remote_addr: str) -> dict[str, object]:
        """Validate answers, then either open a professional review or create a payable order."""
        if not IDEMPOTENCY_PATTERN.fullmatch(idempotency_key or ""):
            raise DietInputError({"request": "A valid idempotency key is required"})
        snapshot = validate_input(payload)
        reasons = review_reasons(snapshot)
        if reasons:
            return {"kind": "review", "review": self._open_review(snapshot, reasons, idempotency_key, remote_addr)}
        if not self.available:
            raise DietPlanUnavailable("Diet plans are not available")
        stored = {key: value for key, value in snapshot.items() if key not in {"name", "phone", "health"}}
        fingerprint = self._fingerprint(snapshot)
        idempotency_hash = self._hash("idempotency", idempotency_key)
        token = self._access_token(idempotency_key)
        now = self._now()
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM ai_diet_orders WHERE idempotency_hash=?", (idempotency_hash,)
            ).fetchone()
            if existing is not None:
                connection.commit()
                if existing["payload_fingerprint"] != fingerprint:
                    raise DietPlanConflict("Idempotency key was reused with different answers")
                if existing["status"] == "cancelled":
                    return self._open_provider_order(existing, token)
                return {"kind": "order", "order": self._view(existing), "accessToken": token, "replayed": True}
            try:
                self._consume(connection, "ip", self._hash("ip", remote_addr), window=15 * 60, limit=8)
                self._consume(connection, "phone", self._hash("phone", str(snapshot["phone"])), window=60 * 60, limit=6)
            except DietPlanRateLimited:
                connection.commit()
                raise
            customer = connection.execute(
                "SELECT id FROM customers WHERE phone_e164=? AND status='active' LIMIT 1",
                (snapshot["phone"],),
            ).fetchone()
            order_id = uuid4().hex
            reference = self._reference()
            while connection.execute("SELECT 1 FROM ai_diet_orders WHERE reference=?", (reference,)).fetchone():
                reference = self._reference()
            targets = compute_targets(snapshot)
            kind = str(snapshot["planKind"])
            connection.execute(
                "INSERT INTO ai_diet_orders(id,reference,access_token_hash,idempotency_hash,payload_fingerprint,source,status,"
                "buyer_name,buyer_phone_e164,customer_id,goal,diet_type,input_encrypted,targets_json,amount_paise,currency,"
                "provider,created_at,updated_at,retention_expires_at,plan_kind,bca_used,gym) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    order_id, reference, self._hash("access", token), idempotency_hash, fingerprint, "paid", "cancelled",
                    snapshot["name"], snapshot["phone"], customer["id"] if customer else None, snapshot["goal"],
                    snapshot["dietType"], self._encrypt(stored), json.dumps(targets, sort_keys=True),
                    int(PLAN_KINDS[kind]["pricePaise"]), CURRENCY,  # type: ignore[arg-type]
                    "razorpay", now, now, now + PLAN_RETENTION_SECONDS, kind, 1 if snapshot.get("bca") else 0, snapshot["gym"],
                ),
            )
            self._event(connection, order_id, f"created:{order_id}", "order_created", "buyer")
            row = self._row(connection, order_id)
            connection.commit()
        return self._open_provider_order(row, token)

    def _open_provider_order(self, row, token: str) -> dict[str, object]:
        try:
            order = self.gateway.create_order(
                amount_paise=int(row["amount_paise"]),
                currency=str(row["currency"]),
                receipt=str(row["reference"]),
                notes={"diet_order_id": str(row["id"]), "purpose": "ai_diet_plan"},
            )
            provider_order_id = str(order.get("id", ""))
            if not PROVIDER_ID.fullmatch(provider_order_id):
                raise PaymentUnavailable("Razorpay returned an invalid order id")
        except PaymentUnavailable as error:
            with self.database.session() as connection:
                connection.execute(
                    "UPDATE ai_diet_orders SET last_error_code='provider_order_failed',updated_at=? WHERE id=?",
                    (self._now(), row["id"]),
                )
            raise DietPlanUnavailable("Payment could not be started") from error
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "UPDATE ai_diet_orders SET status='awaiting_payment',provider_order_id=?,last_error_code=NULL,updated_at=? "
                "WHERE id=? AND status='cancelled'",
                (provider_order_id, self._now(), row["id"]),
            )
            self._event(connection, row["id"], f"provider_order:{provider_order_id}", "provider_order_created", "system")
            fresh = self._row(connection, row["id"])
            connection.commit()
        return {"kind": "order", "order": self._view(fresh), "accessToken": token, "replayed": False}

    def _open_review(self, snapshot: Mapping[str, object], reasons: list[str], idempotency_key: str, remote_addr: str) -> dict[str, object]:
        idempotency_hash = self._hash("review", idempotency_key)
        now = self._now()
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT reference FROM ai_diet_review_requests WHERE idempotency_hash=?", (idempotency_hash,)
            ).fetchone()
            if existing is None:
                try:
                    self._consume(connection, "review-ip", self._hash("ip", remote_addr), window=60 * 60, limit=6)
                except DietPlanRateLimited:
                    connection.commit()
                    raise
                reference = self._reference().replace(REFERENCE_PREFIX, REFERENCE_PREFIX + "R")
                connection.execute(
                    "INSERT INTO ai_diet_review_requests(id,reference,idempotency_hash,buyer_name,buyer_phone_e164,"
                    "reasons_encrypted,status,created_at,updated_at,retention_expires_at,gym) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        uuid4().hex, reference, idempotency_hash, snapshot["name"], snapshot["phone"],
                        self._encrypt(reasons), "open", now, now, now + REVIEW_RETENTION_SECONDS, snapshot.get("gym", "gravity"),
                    ),
                )
            else:
                reference = existing["reference"]
            connection.commit()
        return {
            "reference": reference,
            "reasons": [REVIEW_REASON_LABELS[reason] for reason in reasons],
            "phone": self._gym(snapshot.get("gym"))["phone"] or self.settings.owner_phone,
            "gymName": self._gym(snapshot.get("gym"))["name"],
        }

    def get(self, token: str) -> dict[str, object]:
        return self._view(self._row_by_token(token))

    # ----- BCA report ---------------------------------------------------------------------

    def read_bca(self, image: bytes, *, remote_addr: str) -> dict[str, object]:
        """Read measured values from a BCA report image for the buyer to check.

        The image is sent to the AI once and never stored. Values outside sane ranges are
        dropped, so the buyer only confirms numbers that could be real.
        """
        if not (self.available and self.bca_reader.configured):
            raise DietPlanUnavailable("Report reading is not available")
        media_type = next((kind for magic, kind in BCA_MEDIA_TYPES.items() if image.startswith(magic)), None)
        if media_type is None or not 1024 <= len(image) <= BCA_IMAGE_MAX_BYTES:
            raise DietInputError({"report": "Upload the report as a JPG or PNG image or the PDF from the machine (up to 3 MB)"})
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                self._consume(connection, "bca-ip", self._hash("ip", remote_addr), window=60 * 60, limit=6)
                self._consume(connection, "bca-all", self._hash("bca", "all"), window=24 * 60 * 60, limit=300)
            finally:
                connection.commit()
        record = {"id": uuid4().hex, "result": "failed", "ai_model": self.bca_reader.model, "ai_input_tokens": 0, "ai_output_tokens": 0, "ai_cost_microusd": 0}
        try:
            result = self.bca_reader.read(image, media_type)
            record.update({
                "ai_model": result["model"], "ai_input_tokens": result["inputTokens"],
                "ai_output_tokens": result["outputTokens"], "ai_cost_microusd": result["costMicrousd"] or 0,
            })
            output = result["values"]
            values: dict[str, object] = {}
            if isinstance(output, Mapping) and output.get("isReport") is True:
                for key in BCA_VALUE_KEYS:
                    number = output.get(key)
                    minimum, maximum, _ = BCA_FIELDS[key]
                    if isinstance(number, (int, float)) and not isinstance(number, bool) and minimum <= number <= maximum:
                        values[key] = round(float(number), 2 if key == "waistHipRatio" else 1)
                measured = output.get("measuredOn")
                if isinstance(measured, str) and BCA_DATE.fullmatch(measured):
                    values["measuredOn"] = measured
            is_report = bool(values.get("weightKg")) and ("bodyFatPercent" in values or "fatMassKg" in values)
            record["result"] = "read" if is_report else "not_report"
            return {"isReport": is_report, "values": values if is_report else {}}
        except DietAIError as error:
            raise DietPlanUnavailable("The report could not be read right now") from error
        finally:
            with self.database.session() as connection:
                connection.execute(
                    "INSERT INTO ai_diet_bca_reads(id,result,ai_model,ai_input_tokens,ai_output_tokens,ai_cost_microusd,created_at) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (record["id"], record["result"], record["ai_model"], record["ai_input_tokens"],
                     record["ai_output_tokens"], record["ai_cost_microusd"], self._now()),
                )

    # ----- payment ----------------------------------------------------------------------

    def _verify_signature(self, order_id: str, payment_id: str, signature: str) -> None:
        secret = self.settings.razorpay_key_secret
        if not secret:
            raise DietPlanUnavailable("Razorpay is not configured")
        expected = hmac_new(secret.encode("utf-8"), f"{order_id}|{payment_id}".encode("utf-8"), "sha256").hexdigest()
        if not compare_digest(expected, signature.lower()):
            raise DietPlanVerificationError("Razorpay signature is invalid")

    def _confirm_with_razorpay(self, row, payment: Mapping[str, object]) -> bool:
        """Return True when Razorpay reports the money captured for this order and amount."""
        if str(payment.get("order_id", "")) != str(row["provider_order_id"]):
            raise DietPlanVerificationError("Payment belongs to a different order")
        try:
            amount = int(payment.get("amount", -1))  # type: ignore[arg-type]
        except (TypeError, ValueError) as error:
            raise DietPlanVerificationError("Payment amount is invalid") from error
        if amount != int(row["amount_paise"]) or str(payment.get("currency", "")) != str(row["currency"]):
            raise DietPlanVerificationError("Payment amount or currency does not match")
        status = str(payment.get("status", ""))
        if status == "authorized":
            captured = self.gateway.capture(str(payment["id"]), int(row["amount_paise"]), str(row["currency"]))
            status = str(captured.get("status", ""))
        if status != "captured":
            raise DietPlanVerificationError("Payment is not captured")
        return True

    def verify(self, token: str, *, order_id: str, payment_id: str, signature: str) -> dict[str, object]:
        if not PROVIDER_ID.fullmatch(order_id or "") or not PROVIDER_ID.fullmatch(payment_id or ""):
            raise DietInputError({"payment": "Invalid Razorpay identifiers"})
        if not re.fullmatch(r"[A-Fa-f0-9]{64}", signature or ""):
            raise DietInputError({"payment": "Invalid Razorpay signature"})
        row = self._row_by_token(token)
        if row["provider_order_id"] != order_id:
            raise DietPlanVerificationError("Order does not match")
        if row["status"] in PAID_STATUSES:
            if row["provider_payment_id"] != payment_id:
                raise DietPlanConflict("Order is already paid")
            return self._view(row)
        if row["status"] not in {"awaiting_payment", "payment_failed"}:
            raise DietPlanConflict("Order is not payable")
        self._verify_signature(order_id, payment_id, signature)
        confirmed = False
        try:
            confirmed = self._confirm_with_razorpay(row, self.gateway.fetch_payment(payment_id) | {"id": payment_id})
        except PaymentUnavailable:
            # The signature already proves Razorpay accepted this payment for this order;
            # the webhook or reconciliation marks it confirmed once Razorpay is reachable.
            LOGGER.warning("diet_payment_status_unconfirmed", extra={"event_data": {"reference": row["reference"]}})
        self._mark_paid(str(row["id"]), payment_id, confirmed=confirmed, event_key=f"checkout:{payment_id}", actor="buyer")
        self.start_generation(str(row["id"]))
        return self.get(token)

    def _mark_paid(self, order_id: str, payment_id: str, *, confirmed: bool, event_key: str, actor: str) -> bool:
        now = self._now()
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self._row(connection, order_id)
            if row["status"] in PAID_STATUSES:
                if row["provider_payment_id"] == payment_id:
                    if confirmed and not row["payment_status_confirmed"]:
                        connection.execute(
                            "UPDATE ai_diet_orders SET payment_status_confirmed=1,updated_at=? WHERE id=?", (now, order_id)
                        )
                    self._event(connection, order_id, event_key, "payment_seen_again", actor)
                else:
                    # A second successful payment for the same order needs a manual refund.
                    self._event(connection, order_id, f"extra:{payment_id}", "extra_payment_needs_refund", actor, {"paymentId": payment_id})
                connection.commit()
                return False
            if connection.execute(
                "SELECT 1 FROM ai_diet_orders WHERE provider_payment_id=? AND id<>?", (payment_id, order_id)
            ).fetchone():
                connection.rollback()
                raise DietPlanConflict("Payment is already used by another order")
            connection.execute(
                "UPDATE ai_diet_orders SET status='paid',provider_payment_id=?,payment_status_confirmed=?,paid_at=?,"
                "updated_at=?,last_error_code=NULL WHERE id=? AND status IN ('awaiting_payment','payment_failed')",
                (payment_id, 1 if confirmed else 0, now, now, order_id),
            )
            self._event(connection, order_id, event_key, "payment_verified", actor, {"paymentId": payment_id, "confirmed": confirmed})
            connection.commit()
        return True

    def report_failure(self, token: str) -> dict[str, object]:
        row = self._row_by_token(token)
        with self.database.session() as connection:
            connection.execute(
                "UPDATE ai_diet_orders SET status='payment_failed',updated_at=? WHERE id=? AND status='awaiting_payment'",
                (self._now(), row["id"]),
            )
        return self.get(token)

    def _reconcile_row(self, row, actor: str) -> bool:
        if row["status"] not in {"awaiting_payment", "payment_failed"} or not row["provider_order_id"]:
            return False
        for payment in self.gateway.order_payments(str(row["provider_order_id"])):
            if payment.get("status") not in {"captured", "authorized"}:
                continue
            try:
                self._confirm_with_razorpay(row, payment)
            except DietPlanVerificationError:
                continue
            if self._mark_paid(str(row["id"]), str(payment["id"]), confirmed=True, event_key=f"reconcile:{payment['id']}", actor=actor):
                self.start_generation(str(row["id"]))
                return True
        return False

    def check_payment(self, token: str) -> dict[str, object]:
        row = self._row_by_token(token)
        self._limit("check", str(row["id"]), window=10 * 60, limit=8)
        try:
            self._reconcile_row(row, "buyer")
        except PaymentUnavailable as error:
            raise DietPlanUnavailable("Razorpay could not be reached") from error
        return self.get(token)

    def owns_provider_order(self, order_id: str) -> bool:
        with self.database.session() as connection:
            return connection.execute(
                "SELECT 1 FROM ai_diet_orders WHERE provider_order_id=?", (order_id,)
            ).fetchone() is not None

    def process_webhook(self, event_type: str, payment: Mapping[str, object], order_id: str, event_id: str) -> dict[str, object]:
        """Handle a signature-verified Razorpay webhook for a diet order."""
        with self.database.session() as connection:
            row = connection.execute("SELECT * FROM ai_diet_orders WHERE provider_order_id=?", (order_id,)).fetchone()
        if row is None:
            return {"processed": False, "ignored": True}
        if event_type == "payment.failed":
            with self.database.session() as connection:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    "UPDATE ai_diet_orders SET status='payment_failed',updated_at=? WHERE id=? AND status='awaiting_payment'",
                    (self._now(), row["id"]),
                )
                self._event(connection, row["id"], f"webhook:{event_id}", event_type, "razorpay")
                connection.commit()
            return {"processed": True, "status": "payment_failed"}
        payment_id = str(payment.get("id", ""))
        if not PROVIDER_ID.fullmatch(payment_id):
            raise DietPlanVerificationError("Webhook payment id is invalid")
        try:
            amount = int(payment.get("amount", -1))  # type: ignore[arg-type]
        except (TypeError, ValueError) as error:
            raise DietPlanVerificationError("Webhook amount is invalid") from error
        if amount != int(row["amount_paise"]) or str(payment.get("currency", "")) != str(row["currency"]):
            raise DietPlanVerificationError("Webhook amount or currency mismatch")
        if event_type == "payment.captured" or payment.get("status") == "captured":
            if self._mark_paid(str(row["id"]), payment_id, confirmed=True, event_key=f"webhook:{event_id}", actor="razorpay"):
                self.start_generation(str(row["id"]))
            return {"processed": True, "status": "paid"}
        return {"processed": False, "ignored": True}

    # ----- generation -------------------------------------------------------------------

    def _claim(self, order_id: str, *, force: bool = False) -> bool:
        now = self._now()
        cap = "" if force else f" AND generation_attempts < {MAX_BUYER_ATTEMPTS}"
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                "UPDATE ai_diet_orders SET status='generating',generation_attempts=generation_attempts+1,"
                "generation_lease_until=?,updated_at=? WHERE id=? AND (status IN ('paid','generation_failed') "
                "OR (status='generating' AND COALESCE(generation_lease_until,0) < ?))" + cap,
                (now + GENERATION_LEASE_SECONDS, now, order_id, now),
            )
            connection.commit()
        return cursor.rowcount == 1

    def start_generation(self, order_id: str, *, force: bool = False) -> bool:
        if not self._claim(order_id, force=force):
            return False
        if self.run_inline:
            self._generate(order_id)
        else:
            threading.Thread(target=self._generate, args=(order_id,), name="diet-plan-generation", daemon=True).start()
        return True

    def _finish(self, order_id: str, values: Mapping[str, object], event_type: str, detail: Mapping[str, object]) -> None:
        assignments = ",".join(f"{column}=?" for column in values)
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                f"UPDATE ai_diet_orders SET {assignments},generation_lease_until=NULL,updated_at=? WHERE id=? AND status='generating'",
                (*values.values(), self._now(), order_id),
            )
            attempt = connection.execute("SELECT generation_attempts FROM ai_diet_orders WHERE id=?", (order_id,)).fetchone()
            self._event(connection, order_id, f"{event_type}:{order_id}:{attempt[0] if attempt else 0}", event_type, "system", detail)
            connection.commit()

    def _save_week(self, order_id: str, weeks: list[dict[str, object]], kind: str, usage: Mapping[str, object]) -> None:
        """Store the weeks finished so far, so a buyer can start on week 1 and a retry resumes."""
        now = self._now()
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "UPDATE ai_diet_orders SET plan_encrypted=?,weeks_done=?,generation_lease_until=?,ai_model=?,"
                "ai_input_tokens=?,ai_output_tokens=?,ai_cost_microusd=?,updated_at=? WHERE id=? AND status='generating'",
                (
                    self._encrypt(assemble_plan(kind, weeks)), len(weeks), now + GENERATION_LEASE_SECONDS,
                    usage["model"], usage["input"], usage["output"], usage["cost"], now, order_id,
                ),
            )
            connection.commit()

    def _generate(self, order_id: str) -> None:
        with self._slots:
            usage: dict[str, object] = {"input": 0, "output": 0, "cost": 0, "model": self.generator.model}
            retryable = False
            try:
                with self.database.session() as connection:
                    row = self._row(connection, order_id)
                snapshot = self._decrypt(row["input_encrypted"])
                if not isinstance(snapshot, dict):
                    raise DietAIError("input_unreadable", retryable=False)
                snapshot.setdefault("planKind", row["plan_kind"])
                targets = json.loads(row["targets_json"])
                if "weeks" not in targets:  # orders taken before plan lengths existed
                    targets["weeks"] = [{"week": 1, **{key: targets[key] for key in ("calories", "proteinG", "carbsG", "fatG", "fibreG", "waterLitres")}}]
                kind = str(row["plan_kind"])
                weeks_total = int(PLAN_KINDS[kind]["weeks"])  # type: ignore[arg-type]
                usage.update({
                    "input": int(row["ai_input_tokens"] or 0), "output": int(row["ai_output_tokens"] or 0),
                    "cost": int(row["ai_cost_microusd"] or 0), "model": row["ai_model"] or self.generator.model,
                })
                done: list[dict[str, object]] = []
                stored = self._decrypt(row["plan_encrypted"]) if int(row["weeks_done"] or 0) else None
                if isinstance(stored, dict) and stored.get("version") == 2:
                    done = [dict(week) for week in stored.get("weeks") or []]
                    if done:
                        done[0]["guides"] = {key: stored.get(key) for key in ("summary", "substitutions", "hydrationTips", "eatingOut", "notes")}
                for week in range(len(done) + 1, weeks_total + 1):
                    week_targets = next(item for item in targets["weeks"] if item["week"] == week)
                    avoid = [
                        str(meal["options"][0]["title"])
                        for earlier in done for day in earlier["days"] for meal in day["meals"]  # type: ignore[union-attr]
                    ]
                    request = build_request(snapshot, targets, week=week, avoid_dishes=sorted(set(avoid)) or None)
                    feedback: list[str] | None = None
                    checked = None
                    for _ in range(2):
                        result = self.generator.generate(request, feedback)
                        usage["input"] = int(usage["input"]) + int(result["inputTokens"])  # type: ignore[arg-type]
                        usage["output"] = int(usage["output"]) + int(result["outputTokens"])  # type: ignore[arg-type]
                        usage["cost"] = int(usage["cost"]) + int(result["costMicrousd"] or 0)  # type: ignore[arg-type]
                        usage["model"] = result["model"]
                        try:
                            checked = validate_week(result["plan"], snapshot, week_targets, week=week, with_guides=week == 1)
                            break
                        except PlanValidationError as error:
                            feedback = error.issues
                    if checked is None:
                        raise DietAIError("plan_validation_failed", retryable=True)
                    done.append(checked)
                    self._save_week(order_id, done, kind, usage)
                self._finish(
                    order_id,
                    {
                        "status": "ready",
                        "plan_encrypted": self._encrypt(assemble_plan(kind, done)),
                        "weeks_done": weeks_total,
                        "generated_at": self._now(),
                        "last_error_code": None,
                        "ai_model": usage["model"],
                        "ai_input_tokens": usage["input"],
                        "ai_output_tokens": usage["output"],
                        "ai_cost_microusd": usage["cost"],
                    },
                    "plan_generated",
                    {"model": usage["model"], "costMicrousd": usage["cost"], "weeks": weeks_total},
                )
                return
            except DietAIError as error:
                code, retryable = error.code, error.retryable
            except Exception:  # noqa: BLE001 - any failure must leave the paid order retryable
                LOGGER.exception("diet_plan_generation_crashed", extra={"event_data": {"orderId": order_id}})
                code, retryable = "internal_error", True
            self._finish(
                order_id,
                {
                    "status": "generation_failed",
                    "last_error_code": code,
                    "ai_model": usage["model"],
                    "ai_input_tokens": usage["input"],
                    "ai_output_tokens": usage["output"],
                    "ai_cost_microusd": usage["cost"],
                },
                "generation_failed",
                {"code": code},
            )
            LOGGER.warning("diet_plan_generation_failed", extra={"event_data": {"orderId": order_id, "code": code}})
        if retryable and self.retry_delay is not None:
            with self.database.session() as connection:
                attempts = connection.execute(
                    "SELECT generation_attempts FROM ai_diet_orders WHERE id=?", (order_id,)
                ).fetchone()
            if attempts and int(attempts[0]) < MAX_AUTOMATIC_ATTEMPTS:
                timer = threading.Timer(self.retry_delay, self.start_generation, args=(order_id,))
                timer.daemon = True
                timer.start()

    def retry(self, token: str) -> dict[str, object]:
        row = self._row_by_token(token)
        if row["status"] != "generation_failed":
            raise DietPlanConflict("Plan is not waiting for a retry")
        if not self.start_generation(str(row["id"])):
            raise DietPlanConflict("Retry limit reached. The gym will help you.")
        return self.get(token)

    def resume_pending(self) -> int:
        """Restart generation for paid orders interrupted by a restart."""
        now = self._now()
        with self.database.session() as connection:
            rows = connection.execute(
                "SELECT id FROM ai_diet_orders WHERE status='paid' "
                "OR (status='generating' AND COALESCE(generation_lease_until,0) < ?)",
                (now,),
            ).fetchall()
        return sum(1 for row in rows if self.start_generation(str(row["id"])))

    # ----- Hindi version ------------------------------------------------------------------

    def _translation(self, connection, order_id: str, language: str):
        return connection.execute(
            "SELECT * FROM ai_diet_translations WHERE order_id=? AND language=?", (order_id, language)
        ).fetchone()

    def _hindi_view(self, order) -> dict[str, object]:
        if order["status"] != "ready" or order["plan_encrypted"] is None:
            return {"status": "none", "canRequest": False, "plan": None}
        with self.database.session() as connection:
            row = self._translation(connection, str(order["id"]), "hi")
        status = "none" if row is None else str(row["status"])
        if status == "translating" and int(row["lease_until"] or 0) < self._now():
            status = "failed"  # interrupted by a restart
        plan = self._decrypt(row["plan_encrypted"]) if status == "ready" else None
        if status == "ready" and not isinstance(plan, dict):
            return {"status": "none", "canRequest": False, "plan": None}
        if isinstance(plan, dict):
            plan = normalize_plan(plan)
        attempts = int(row["attempts"]) if row is not None else 0
        return {
            "status": status,
            "canRequest": status in {"none", "failed"} and attempts < MAX_TRANSLATION_ATTEMPTS and self.translator.configured,
            "plan": plan,
        }

    def translate_hindi(self, token: str) -> dict[str, object]:
        """Translate a ready plan into Hindi once; later requests return the saved version for free."""
        row = self._row_by_token(token)
        if row["status"] != "ready" or row["plan_encrypted"] is None:
            raise DietPlanConflict("Plan is not ready")
        order_id, now = str(row["id"]), self._now()
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current = self._translation(connection, order_id, "hi")
            started = current is not None and (
                current["status"] == "ready"
                or (current["status"] == "translating" and int(current["lease_until"] or 0) >= now)
            )
            attempt = (int(current["attempts"]) if current is not None else 0) + 1
            if started:
                connection.rollback()
            elif attempt > MAX_TRANSLATION_ATTEMPTS:
                raise DietPlanConflict("The Hindi version could not be made. The gym will help you.")
            elif not self.translator.configured:
                raise DietPlanUnavailable("Hindi version is not available")
            else:
                self._start_translation(connection, order_id, attempt, now)
        if started:
            return self.get(token)
        if self.run_inline:
            self._translate(order_id, "hi")
        else:
            threading.Thread(target=self._translate, args=(order_id, "hi"), name="diet-plan-translation", daemon=True).start()
        return self.get(token)

    def _start_translation(self, connection, order_id: str, attempt: int, now: int) -> None:
        connection.execute(
            "INSERT INTO ai_diet_translations(order_id,language,status,attempts,lease_until,created_at,updated_at) "
            "VALUES (?,'hi','translating',?,?,?,?) ON CONFLICT(order_id,language) DO UPDATE SET status='translating',"
            "attempts=excluded.attempts,lease_until=excluded.lease_until,last_error_code=NULL,updated_at=excluded.updated_at",
            (order_id, attempt, now + TRANSLATION_LEASE_SECONDS, now, now),
        )
        self._event(connection, order_id, f"translation_started:{order_id}:hi:{attempt}", "translation_started", "buyer", {"language": "hi"})
        connection.commit()

    def _finish_translation(self, order_id: str, language: str, values: Mapping[str, object], event_type: str, detail: Mapping[str, object]) -> None:
        assignments = ",".join(f"{column}=?" for column in values)
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                f"UPDATE ai_diet_translations SET {assignments},lease_until=NULL,updated_at=? "
                "WHERE order_id=? AND language=? AND status='translating'",
                (*values.values(), self._now(), order_id, language),
            )
            attempt = self._translation(connection, order_id, language)
            key = f"{event_type}:{order_id}:{language}:{attempt['attempts'] if attempt else 0}"
            self._event(connection, order_id, key, event_type, "system", detail)
            connection.commit()

    def _translate(self, order_id: str, language: str) -> None:
        usage = {"ai_model": self.translator.model, "ai_input_tokens": 0, "ai_output_tokens": 0, "ai_cost_microusd": 0}
        try:
            with self._slots:
                with self.database.session() as connection:
                    row = self._row(connection, order_id)
                plan = self._stored_plan(row)
                if plan is None:
                    raise DietAIError("plan_unreadable", retryable=False)
                texts = plan_texts(plan)
                done: dict[int, str] = {}
                numbered = list(enumerate(texts, start=1))
                # Long monthly plans go in chunks; pieces that fail the checks are sent once more with the reasons.
                for offset in range(0, len(numbered), TRANSLATION_CHUNK):
                    pending = dict(numbered[offset:offset + TRANSLATION_CHUNK])
                    feedback: list[str] | None = None
                    for _ in range(2):
                        result = self.translator.translate(pending, feedback)
                        usage["ai_model"] = result["model"]
                        usage["ai_input_tokens"] += int(result["inputTokens"])  # type: ignore[operator]
                        usage["ai_output_tokens"] += int(result["outputTokens"])  # type: ignore[operator]
                        usage["ai_cost_microusd"] += int(result["costMicrousd"] or 0)  # type: ignore[operator]
                        feedback = []
                        for key, source in pending.items():
                            text = str(result["texts"].get(key, ""))  # type: ignore[union-attr]
                            problem = translation_problem(source, text)
                            if problem:
                                feedback.append(f"id {key}: {problem}")
                            else:
                                done[key] = text
                        pending = {key: source for key, source in pending.items() if key not in done}
                        if not pending:
                            break
                    if pending:
                        raise DietAIError("translation_validation_failed", retryable=True)
                hindi = {texts[key - 1]: text for key, text in done.items()}
                translated = map_plan_text(plan, lambda value: hindi.get(value, value))
            self._finish_translation(
                order_id, language,
                {"status": "ready", "plan_encrypted": self._encrypt(translated), "last_error_code": None, **usage},
                "plan_translated",
                {"language": language, "model": usage["ai_model"], "costMicrousd": usage["ai_cost_microusd"]},
            )
            return
        except DietAIError as error:
            code = error.code
        except Exception:  # noqa: BLE001 - a failed translation must stay retryable
            LOGGER.exception("diet_plan_translation_crashed", extra={"event_data": {"orderId": order_id}})
            code = "internal_error"
        self._finish_translation(
            order_id, language, {"status": "failed", "last_error_code": code, **usage},
            "translation_failed", {"language": language, "code": code},
        )
        LOGGER.warning("diet_plan_translation_failed", extra={"event_data": {"orderId": order_id, "code": code}})

    # ----- documents --------------------------------------------------------------------

    def _brand(self, gym: object = "gravity") -> Brand:
        details = self._gym(gym)
        phone = str(details["phone"] or "")
        if re.fullmatch(r"\+91\d{10}", phone):
            phone = f"+91 {phone[3:8]} {phone[8:]}"
        return Brand(str(details["name"]), phone, details["accent"], details["dark"], details["logo"])  # type: ignore[arg-type]

    def _pdf(self, row) -> tuple[str, bytes]:
        if row["status"] != "ready":
            raise DietPlanConflict("Plan is not ready")
        plan = self._stored_plan(row)
        snapshot = self._decrypt(row["input_encrypted"]) or {}
        if plan is None:
            raise DietPlanNotFound("Plan is no longer stored")
        data = render_plan_pdf(
            brand=self._brand(row["gym"]),
            reference=str(row["reference"]),
            buyer_name=str(row["buyer_name"]),
            generated_at=int(row["generated_at"]),
            snapshot=snapshot if isinstance(snapshot, dict) else {},
            targets=json.loads(row["targets_json"]),
            plan=plan,
        )
        slug = re.sub(r"[^A-Za-z0-9]+", "-", str(self._gym(row["gym"])["name"])).strip("-") or "Gym"
        return f"{slug}-Diet-Plan-{row['reference']}.pdf", data

    def pdf(self, token: str) -> tuple[str, bytes]:
        return self._pdf(self._row_by_token(token))

    # ----- retention --------------------------------------------------------------------

    def purge_expired(self) -> int:
        """Remove stored answers and plans after a year; keep the payment record."""
        now = self._now()
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                "UPDATE ai_diet_orders SET input_encrypted='purged',plan_encrypted=NULL,updated_at=? "
                "WHERE retention_expires_at<=? AND input_encrypted<>'purged'",
                (now, now),
            )
            connection.execute(
                "UPDATE ai_diet_translations SET plan_encrypted=NULL WHERE plan_encrypted IS NOT NULL "
                "AND order_id IN (SELECT id FROM ai_diet_orders WHERE input_encrypted='purged')"
            )
            connection.execute("DELETE FROM ai_diet_review_requests WHERE retention_expires_at<=?", (now,))
            connection.execute("DELETE FROM ai_diet_bca_reads WHERE created_at<=?", (now - PLAN_RETENTION_SECONDS,))
            connection.execute(
                "DELETE FROM ai_diet_rate_limits WHERE window_started_at<? AND COALESCE(blocked_until,0)<?",
                (now - 7 * 24 * 60 * 60, now),
            )
            connection.commit()
        return max(0, cursor.rowcount)

    # ----- administration ---------------------------------------------------------------

    def _require(self, session: AdminSessionIdentity, permission: str) -> None:
        self.admin_service.require_permission(session, permission)

    def _audit(self, session: AdminSessionIdentity, action: str, order_id: str, metadata: Mapping[str, object] | None = None) -> None:
        with self.database.session() as connection:
            self.admin_service._audit(
                connection, session.admin_user_id, action, target_type="diet_plan_order", target_id=order_id, metadata=metadata
            )

    @staticmethod
    def _admin_row(row) -> dict[str, object]:
        return {
            "id": row["id"],
            "reference": row["reference"],
            "source": row["source"],
            "status": row["status"],
            "buyerName": row["buyer_name"],
            "buyerPhone": row["buyer_phone_e164"],
            "customerId": row["customer_id"],
            "goal": GOAL_LABELS.get(str(row["goal"]), row["goal"]),
            "dietType": DIET_LABELS.get(str(row["diet_type"]), row["diet_type"]),
            "amountPaise": int(row["amount_paise"]),
            "planKind": row["plan_kind"],
            "bcaUsed": bool(row["bca_used"]),
            "weeksDone": int(row["weeks_done"] or 0),
            "gym": row["gym"],
            "gymName": GYM_BRANDS.get(str(row["gym"]), GYM_BRANDS["gravity"])[0],
            "providerOrderId": row["provider_order_id"],
            "providerPaymentId": row["provider_payment_id"],
            "paymentConfirmed": bool(row["payment_status_confirmed"]),
            "paidAt": row["paid_at"],
            "generationAttempts": int(row["generation_attempts"]),
            "lastErrorCode": row["last_error_code"],
            "aiModel": row["ai_model"],
            "aiCostMicrousd": row["ai_cost_microusd"],
            "generatedAt": row["generated_at"],
            "pdfAvailable": row["status"] == "ready" and row["plan_encrypted"] is not None,
            "refundStatus": row["refund_status"],
            "refundReference": row["refund_reference"],
            "createdAt": int(row["created_at"]),
        }

    def admin_summary(self, session: AdminSessionIdentity) -> dict[str, object]:
        self._require(session, "payments.read")
        with self.database.session() as connection:
            counts = {
                row["status"]: int(row["total"])
                for row in connection.execute(
                    "SELECT status,COUNT(*) AS total FROM ai_diet_orders WHERE source='paid' GROUP BY status"
                )
            }
            money = connection.execute(
                "SELECT COUNT(*) AS sold,COALESCE(SUM(amount_paise),0) AS gross,"
                "COALESCE(SUM(CASE WHEN refund_status='refunded' THEN amount_paise ELSE 0 END),0) AS refunded "
                "FROM ai_diet_orders WHERE source='paid' AND status IN ('paid','generating','ready','generation_failed')"
            ).fetchone()
            cost = connection.execute(
                "SELECT (SELECT COALESCE(SUM(ai_cost_microusd),0) FROM ai_diet_orders)"
                "+(SELECT COALESCE(SUM(ai_cost_microusd),0) FROM ai_diet_translations)"
                "+(SELECT COALESCE(SUM(ai_cost_microusd),0) FROM ai_diet_bca_reads)"
            ).fetchone()[0]
            reviews = connection.execute("SELECT COUNT(*) FROM ai_diet_review_requests WHERE status='open'").fetchone()[0]
            kinds = {
                row["plan_kind"]: int(row["total"])
                for row in connection.execute(
                    "SELECT plan_kind,COUNT(*) AS total FROM ai_diet_orders WHERE source='paid' "
                    "AND status IN ('paid','generating','ready','generation_failed') GROUP BY plan_kind"
                )
            }
            bca_reads = connection.execute("SELECT COUNT(*) FROM ai_diet_bca_reads WHERE result='read'").fetchone()[0]
            alerts = connection.execute(
                "SELECT COUNT(*) FROM ai_diet_events WHERE event_type='extra_payment_needs_refund'"
            ).fetchone()[0]
        return {
            "enabled": self.available,
            "featureSwitch": self.settings.diet_plan_enabled,
            "paymentsConfigured": self.gateway.configured,
            "aiConfigured": self.generator.configured,
            "aiModel": self.generator.model,
            "paymentMode": self.settings.razorpay_mode,
            "pricePaise": PRICE_PAISE,
            "plans": {kind: details["pricePaise"] for kind, details in PLAN_KINDS.items()},
            "soldWeekly": kinds.get("weekly", 0),
            "soldMonthly": kinds.get("monthly", 0),
            "bcaReads": int(bca_reads),
            "planPageUrl": self.settings.diet_plan_page_url,
            "sold": int(money["sold"]),
            "grossPaise": int(money["gross"]),
            "refundedPaise": int(money["refunded"]),
            "netPaise": int(money["gross"]) - int(money["refunded"]),
            "ready": counts.get("ready", 0),
            "failed": counts.get("generation_failed", 0),
            "pending": counts.get("paid", 0) + counts.get("generating", 0),
            "awaitingPayment": counts.get("awaiting_payment", 0) + counts.get("payment_failed", 0),
            "aiCostMicrousd": int(cost),
            "openReviews": int(reviews),
            "extraPaymentAlerts": int(alerts),
        }

    def admin_list(self, session: AdminSessionIdentity, *, status: str = "", query: str = "", limit: int = 100) -> list[dict[str, object]]:
        self._require(session, "payments.read")
        clauses, params = [], []
        if status:
            clauses.append("status=?")
            params.append(status)
        cleaned = " ".join(str(query).split())[:60]
        if cleaned:
            clauses.append("(reference LIKE ? OR buyer_name LIKE ? OR buyer_phone_e164 LIKE ? OR provider_payment_id LIKE ?)")
            params.extend([f"%{cleaned}%"] * 4)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        bounded = max(1, min(int(limit), 500))
        with self.database.session() as connection:
            rows = connection.execute(
                f"SELECT * FROM ai_diet_orders{where} ORDER BY created_at DESC LIMIT ?", (*params, bounded)
            ).fetchall()
        return [self._admin_row(row) for row in rows]

    def _admin_order(self, order_id: str):
        with self.database.session() as connection:
            return self._row(connection, order_id)

    def admin_detail(self, session: AdminSessionIdentity, order_id: str) -> dict[str, object]:
        self._require(session, "payments.read")
        row = self._admin_order(order_id)
        with self.database.session() as connection:
            events = connection.execute(
                "SELECT event_type,actor,detail_json,created_at FROM ai_diet_events WHERE order_id=? ORDER BY id",
                (order_id,),
            ).fetchall()
        result = self._admin_row(row)
        result["targets"] = json.loads(row["targets_json"])
        result["events"] = [
            {"type": event["event_type"], "actor": event["actor"], "detail": json.loads(event["detail_json"]), "at": event["created_at"]}
            for event in events
        ]
        try:
            self._require(session, "diet.manage")
            result["inputs"] = self._decrypt(row["input_encrypted"])
        except AdminForbidden:
            result["inputs"] = None
        return result

    def admin_retry(self, session: AdminSessionIdentity, order_id: str) -> dict[str, object]:
        self._require(session, "diet.manage")
        row = self._admin_order(order_id)
        if row["status"] not in {"generation_failed", "paid", "generating"}:
            raise DietPlanConflict("Only paid plans that have not been generated can be retried")
        if not self.start_generation(order_id, force=True):
            raise DietPlanConflict("Generation is already running")
        self._audit(session, "diet_plan.retry", order_id)
        return self._admin_row(self._admin_order(order_id))

    def admin_reissue_link(self, session: AdminSessionIdentity, order_id: str) -> dict[str, object]:
        self._require(session, "payments.record")
        self._admin_order(order_id)
        token = self._b64(secrets.token_bytes(32))
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "UPDATE ai_diet_orders SET access_token_hash=?,updated_at=? WHERE id=?",
                (self._hash("access", token), self._now(), order_id),
            )
            self._event(connection, order_id, f"reissue:{uuid4().hex}", "link_reissued", f"admin:{session.admin_user_id}")
            connection.commit()
        self._audit(session, "diet_plan.reissue_link", order_id)
        return {"accessToken": token}

    def admin_set_refund(self, session: AdminSessionIdentity, order_id: str, status: object, reference: object) -> dict[str, object]:
        self._require(session, "payments.record")
        if status not in {"none", "requested", "refunded"}:
            raise DietInputError({"refundStatus": "Choose none, requested or refunded"})
        clean_reference = " ".join(str(reference or "").split())[:60] or None
        if status == "refunded" and not (clean_reference and re.fullmatch(r"[A-Za-z0-9_\-./ ]{4,60}", clean_reference)):
            raise DietInputError({"refundReference": "Enter the Razorpay refund ID"})
        row = self._admin_order(order_id)
        if row["source"] != "paid" or row["status"] not in PAID_STATUSES:
            raise DietPlanConflict("Only paid orders can be refunded")
        now = self._now()
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "UPDATE ai_diet_orders SET refund_status=?,refund_reference=?,refunded_at=?,updated_at=? WHERE id=?",
                (status, clean_reference, now if status == "refunded" else None, now, order_id),
            )
            self._event(connection, order_id, f"refund:{uuid4().hex}", f"refund_{status}", f"admin:{session.admin_user_id}", {"reference": clean_reference})
            connection.commit()
        self._audit(session, "diet_plan.refund_status", order_id, {"status": status})
        return self._admin_row(self._admin_order(order_id))

    def admin_pdf(self, session: AdminSessionIdentity, order_id: str) -> tuple[str, bytes]:
        self._require(session, "diet.manage")
        result = self._pdf(self._admin_order(order_id))
        self._audit(session, "diet_plan.pdf_download", order_id)
        return result

    def admin_export_csv(self, session: AdminSessionIdentity) -> bytes:
        self._require(session, "payments.read")
        with self.database.session() as connection:
            rows = connection.execute("SELECT * FROM ai_diet_orders ORDER BY created_at").fetchall()
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow([
            "Reference", "Created (IST)", "Source", "Status", "Plan", "BCA report", "Buyer", "Mobile", "Amount (Rs)", "Razorpay order",
            "Razorpay payment", "Payment confirmed", "Paid (IST)", "Refund status", "Refund reference",
            "Generated (IST)", "AI model", "AI cost (USD)",
        ])

        def stamp(value: object) -> str:
            return datetime.fromtimestamp(int(value), IST).strftime("%Y-%m-%d %H:%M") if value else ""

        for row in rows:
            cost = row["ai_cost_microusd"]
            writer.writerow([
                row["reference"], stamp(row["created_at"]), row["source"], row["status"],
                row["plan_kind"], "yes" if row["bca_used"] else "no",
                _csv_safe(row["buyer_name"]), _csv_safe(row["buyer_phone_e164"]),
                f"{int(row['amount_paise']) / 100:.2f}", row["provider_order_id"] or "", row["provider_payment_id"] or "",
                "yes" if row["payment_status_confirmed"] else "no", stamp(row["paid_at"]), row["refund_status"],
                _csv_safe(row["refund_reference"] or ""), stamp(row["generated_at"]), row["ai_model"] or "",
                f"{int(cost) / 1_000_000:.4f}" if cost is not None else "",
            ])
        self._audit(session, "diet_plan.export", "all", {"rows": len(rows)})
        return buffer.getvalue().encode("utf-8-sig")

    def admin_reconcile(self, session: AdminSessionIdentity) -> dict[str, int]:
        self._require(session, "payments.record")
        since = self._now() - 3 * 24 * 60 * 60
        with self.database.session() as connection:
            rows = connection.execute(
                "SELECT * FROM ai_diet_orders WHERE status IN ('awaiting_payment','payment_failed') "
                "AND provider_order_id IS NOT NULL AND created_at>=?",
                (since,),
            ).fetchall()
        recovered = 0
        for row in rows:
            try:
                recovered += 1 if self._reconcile_row(row, f"admin:{session.admin_user_id}") else 0
            except PaymentUnavailable as error:
                raise DietPlanUnavailable("Razorpay could not be reached") from error
        resumed = self.resume_pending()
        self._audit(session, "diet_plan.reconcile", "all", {"checked": len(rows), "recovered": recovered})
        return {"checked": len(rows), "recovered": recovered, "resumed": resumed}

    # ----- staff access to the free planner ------------------------------------------------
    # Once the paid plan is on, the website forwards visitors from the free planner to it. Logged-in
    # staff keep the free planner with a signed pass; the admin session lives on another origin.

    def _planner_signature(self, payload: str) -> str:
        return self._b64(hmac_new(self._key, f"diet-planner-pass\0{payload}".encode("ascii"), "sha256").digest())

    def admin_planner_pass(self, session: AdminSessionIdentity) -> dict[str, object]:
        expires = self._now() + STAFF_PASS_TTL_SECONDS
        payload = self._b64(json.dumps({"aid": session.admin_user_id, "exp": expires}, sort_keys=True).encode("utf-8"))
        self._audit(session, "diet_plan.planner_pass", "free_planner")
        return {"url": f"{self._site_url(PLANNER_PAGE_PATH)}#staff={payload}.{self._planner_signature(payload)}", "expiresAt": expires}

    def verify_planner_pass(self, value: str | None) -> int:
        """Return the pass expiry, or refuse a pass that is forged, expired or belongs to a disabled account."""
        try:
            payload, signature = (value or "").split(".", 1)
            if not compare_digest(signature, self._planner_signature(payload)):
                raise ValueError("signature")
            decoded = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
            admin_id, expires = str(decoded["aid"]), int(decoded["exp"])
        except (ValueError, TypeError, KeyError, UnicodeError) as error:
            raise AdminForbidden("Invalid planner pass") from error
        if expires <= self._now():
            raise AdminForbidden("Planner pass expired")
        with self.database.session() as connection:
            row = connection.execute("SELECT status FROM admin_users WHERE id=?", (admin_id,)).fetchone()
        if not row or row["status"] != "active":
            raise AdminForbidden("Planner pass account is not active")
        return expires

    def admin_reviews(self, session: AdminSessionIdentity, *, status: str = "") -> list[dict[str, object]]:
        self._require(session, "diet.manage")
        with self.database.session() as connection:
            rows = connection.execute(
                "SELECT * FROM ai_diet_review_requests" + (" WHERE status=?" if status else "") + " ORDER BY created_at DESC LIMIT 200",
                (status,) if status else (),
            ).fetchall()
        result = []
        for row in rows:
            reasons = self._decrypt(row["reasons_encrypted"]) or []
            result.append({
                "id": row["id"],
                "reference": row["reference"],
                "buyerName": row["buyer_name"],
                "buyerPhone": row["buyer_phone_e164"],
                "reasons": [REVIEW_REASON_LABELS.get(str(reason), str(reason)) for reason in reasons],  # type: ignore[union-attr]
                "status": row["status"],
                "createdAt": int(row["created_at"]),
            })
        return result

    def admin_review_status(self, session: AdminSessionIdentity, review_id: str, status: object) -> dict[str, object]:
        self._require(session, "diet.manage")
        if status not in {"open", "contacted", "closed"}:
            raise DietInputError({"status": "Choose open, contacted or closed"})
        with self.database.session() as connection:
            cursor = connection.execute(
                "UPDATE ai_diet_review_requests SET status=?,updated_at=? WHERE id=?", (status, self._now(), review_id)
            )
            self.admin_service._audit(
                connection, session.admin_user_id, "diet_plan.review_status",
                target_type="diet_plan_review", target_id=review_id, metadata={"status": status},
            )
        if cursor.rowcount != 1:
            raise DietPlanNotFound("Review request not found")
        return {"id": review_id, "status": status}


def _csv_safe(value: object) -> str:
    text = str(value or "")
    return "'" + text if text[:1] in {"=", "+", "-", "@"} else text
