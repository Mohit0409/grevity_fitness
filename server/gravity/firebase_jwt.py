from __future__ import annotations

import base64
import json
import os
import re
import time
from importlib.util import find_spec
from threading import Lock
from typing import Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from .config import Settings
from .firebase_auth import (
    FirebaseAccountDisabled,
    FirebaseAdminVerifier,
    FirebaseUnavailable,
    InvalidFirebaseToken,
    VerifiedFirebaseIdentity,
)

GOOGLE_CERTS_URL = (
    "https://www.googleapis.com/robot/v1/metadata/x509/"
    "securetoken@system.gserviceaccount.com"
)
ACCOUNT_LOOKUP_URL = "https://identitytoolkit.googleapis.com/v1/accounts:lookup"
MAX_REMOTE_BODY = 262_144
MAX_CACHE_SECONDS = 86_400


def _decode_segment(value: str, *, maximum: int) -> bytes:
    if not value or len(value) > maximum * 2:
        raise InvalidFirebaseToken("Invalid Firebase token")
    try:
        padded = value + "=" * (-len(value) % 4)
        decoded = base64.b64decode(padded, altchars=b"-_", validate=True)
    except (ValueError, TypeError) as error:
        raise InvalidFirebaseToken("Invalid Firebase token") from error
    if len(decoded) > maximum:
        raise InvalidFirebaseToken("Invalid Firebase token")
    return decoded


def _json_object(raw: bytes) -> dict[str, object]:
    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            if not isinstance(key, str) or key in result:
                raise ValueError("duplicate or invalid JSON key")
            result[key] = value
        return result

    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_pairs)
    except (UnicodeError, json.JSONDecodeError, ValueError) as error:
        raise InvalidFirebaseToken("Invalid Firebase token") from error
    if not isinstance(value, dict):
        raise InvalidFirebaseToken("Invalid Firebase token")
    return value


class FirebaseJwtVerifier(FirebaseAdminVerifier):
    """Verify Firebase ID tokens without the heavyweight Firebase Admin SDK."""

    def __init__(
        self,
        settings: Settings,
        *,
        opener: Callable[..., object] = urlopen,
        clock: Callable[[], float] = time.time,
    ) -> None:
        super().__init__(settings)
        self._opener = opener
        self._clock = clock
        self._cert_lock = Lock()
        self._certificates: dict[str, str] = {}
        self._certificates_expire_at = 0

    @property
    def configured(self) -> bool:
        if self.settings.production and os.environ.get("FIREBASE_AUTH_EMULATOR_HOST"):
            return False
        return bool(
            self.settings.firebase_project_id
            and self.settings.firebase_web_api_key
            and find_spec("cryptography") is not None
        )

    def probe(self) -> None:
        if not self.configured:
            raise FirebaseUnavailable("Firebase JWT verifier is not configured")
        if not self._fetch_certificates():
            raise FirebaseUnavailable("Firebase signing keys are unavailable")

    def _fetch_certificates(self, *, force: bool = False) -> dict[str, str]:
        now = int(self._clock())
        with self._cert_lock:
            if not force and self._certificates and now < self._certificates_expire_at:
                return dict(self._certificates)
            request = Request(
                GOOGLE_CERTS_URL,
                method="GET",
                headers={"Accept": "application/json", "User-Agent": "GravityFirebaseJWT/1.0"},
            )
            try:
                with self._opener(request, timeout=8) as response:
                    status = getattr(response, "status", 200)
                    body = response.read(MAX_REMOTE_BODY + 1)
                    cache_control = response.headers.get("Cache-Control", "")
            except (HTTPError, URLError, OSError, TimeoutError) as error:
                raise FirebaseUnavailable("Firebase signing keys are temporarily unavailable") from error
            if status != 200 or len(body) > MAX_REMOTE_BODY:
                raise FirebaseUnavailable("Firebase signing keys are temporarily unavailable")
            try:
                document = json.loads(body.decode("utf-8"))
            except (UnicodeError, json.JSONDecodeError) as error:
                raise FirebaseUnavailable("Firebase signing keys are invalid") from error
            if not isinstance(document, dict):
                raise FirebaseUnavailable("Firebase signing keys are invalid")
            certificates = {
                str(kid): value
                for kid, value in document.items()
                if isinstance(kid, str) and 1 <= len(kid) <= 256 and isinstance(value, str)
            }
            if not certificates:
                raise FirebaseUnavailable("Firebase signing keys are invalid")
            match = re.search(r"(?:^|,)\s*max-age=(\d+)", cache_control, flags=re.IGNORECASE)
            max_age = int(match.group(1)) if match else 300
            max_age = max(60, min(max_age, MAX_CACHE_SECONDS))
            self._certificates = certificates
            self._certificates_expire_at = now + max_age
            return dict(certificates)

    def _lookup_account(self, id_token: str, *, uid: str, auth_time: int) -> None:
        url = f"{ACCOUNT_LOOKUP_URL}?key={quote(self.settings.firebase_web_api_key, safe='')}"
        request = Request(
            url,
            data=json.dumps({"idToken": id_token}, separators=(",", ":")).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "GravityFirebaseJWT/1.0",
            },
        )
        try:
            with self._opener(request, timeout=8) as response:
                status = getattr(response, "status", 200)
                body = response.read(MAX_REMOTE_BODY + 1)
        except HTTPError as error:
            body = error.read(MAX_REMOTE_BODY + 1)
            message = ""
            try:
                payload = json.loads(body.decode("utf-8"))
                message = str(((payload.get("error") or {}).get("message") or ""))
            except Exception:
                pass
            if "USER_DISABLED" in message:
                raise FirebaseAccountDisabled("Firebase account is disabled") from error
            if error.code in {400, 401}:
                raise InvalidFirebaseToken("Invalid Firebase token") from error
            raise FirebaseUnavailable("Firebase account verification is temporarily unavailable") from error
        except (URLError, OSError, TimeoutError) as error:
            raise FirebaseUnavailable("Firebase account verification is temporarily unavailable") from error
        if status != 200 or len(body) > MAX_REMOTE_BODY:
            raise FirebaseUnavailable("Firebase account verification is temporarily unavailable")
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as error:
            raise FirebaseUnavailable("Firebase account verification returned invalid data") from error
        users = payload.get("users") if isinstance(payload, dict) else None
        if not isinstance(users, list) or len(users) != 1 or not isinstance(users[0], Mapping):
            raise InvalidFirebaseToken("Firebase account is unavailable")
        user = users[0]
        if user.get("localId") != uid:
            raise InvalidFirebaseToken("Firebase account does not match token")
        if user.get("tenantId") is not None:
            raise InvalidFirebaseToken("Firebase tenant identities are not enabled")
        if user.get("disabled") is True:
            raise FirebaseAccountDisabled("Firebase account is disabled")
        valid_since = user.get("validSince")
        if valid_since not in (None, ""):
            try:
                valid_since_value = int(valid_since)
            except (TypeError, ValueError) as error:
                raise FirebaseUnavailable("Firebase account verification returned invalid data") from error
            if auth_time < valid_since_value:
                raise InvalidFirebaseToken("Firebase token has been revoked")

    def verify(self, id_token: str) -> VerifiedFirebaseIdentity:
        if not isinstance(id_token, str) or not 20 <= len(id_token) <= 16_384:
            raise InvalidFirebaseToken("Invalid Firebase token")
        parts = id_token.split(".")
        if len(parts) != 3:
            raise InvalidFirebaseToken("Invalid Firebase token")
        header = _json_object(_decode_segment(parts[0], maximum=4096))
        payload = _json_object(_decode_segment(parts[1], maximum=12_288))
        signature = _decode_segment(parts[2], maximum=2048)
        if header.get("alg") != "RS256":
            raise InvalidFirebaseToken("Firebase token algorithm is invalid")
        kid = header.get("kid")
        if not isinstance(kid, str) or not 1 <= len(kid) <= 256:
            raise InvalidFirebaseToken("Firebase token key ID is invalid")

        now = int(self._clock())
        exp = payload.get("exp")
        iat = payload.get("iat")
        auth_time = payload.get("auth_time")
        for name, value in (("exp", exp), ("iat", iat), ("auth_time", auth_time)):
            if isinstance(value, bool) or not isinstance(value, int):
                raise InvalidFirebaseToken(f"Firebase {name} claim is invalid")
        if exp <= now:
            raise InvalidFirebaseToken("Firebase token has expired")
        if iat > now + 60:
            raise InvalidFirebaseToken("Firebase token issued-at time is invalid")
        if auth_time > now + 60:
            raise InvalidFirebaseToken("Firebase authentication time is invalid")

        certificates = self._fetch_certificates()
        certificate_pem = certificates.get(kid)
        if certificate_pem is None:
            certificate_pem = self._fetch_certificates(force=True).get(kid)
        if certificate_pem is None:
            raise InvalidFirebaseToken("Firebase token key ID is unknown")
        self._verify_signature(
            certificate_pem,
            f"{parts[0]}.{parts[1]}".encode("ascii"),
            signature,
        )

        subject = payload.get("sub")
        if not isinstance(subject, str) or not 1 <= len(subject) <= 128:
            raise InvalidFirebaseToken("Firebase token subject is invalid")
        self._lookup_account(id_token, uid=subject, auth_time=auth_time)
        normalized = dict(payload)
        normalized["uid"] = subject
        return self._identity_from_claims(normalized)

    @staticmethod
    def _verify_signature(certificate_pem: str, signing_input: bytes, signature: bytes) -> None:
        try:
            from cryptography import x509
            from cryptography.exceptions import InvalidSignature
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.asymmetric import padding, rsa
        except ImportError as error:
            raise FirebaseUnavailable("cryptography is required for Firebase verification") from error
        try:
            certificate = x509.load_pem_x509_certificate(certificate_pem.encode("ascii"))
            public_key = certificate.public_key()
            if not isinstance(public_key, rsa.RSAPublicKey):
                raise InvalidFirebaseToken("Firebase signing key is invalid")
            public_key.verify(signature, signing_input, padding.PKCS1v15(), hashes.SHA256())
        except InvalidFirebaseToken:
            raise
        except InvalidSignature as error:
            raise InvalidFirebaseToken("Firebase token signature is invalid") from error
        except (ValueError, TypeError) as error:
            raise FirebaseUnavailable("Firebase signing certificate is invalid") from error
