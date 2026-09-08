from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import time
import unittest

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import NameOID

from server.gravity.config import Settings
from server.gravity.firebase_auth import (
    FirebaseAccountDisabled,
    InvalidFirebaseToken,
)
from server.gravity.firebase_jwt import FirebaseJwtVerifier, GOOGLE_CERTS_URL

ROOT = Path(__file__).resolve().parents[2]
TEST_SECRET = "jwt-verifier-test-secret-that-is-long-enough"


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _certificate(private_key) -> str:
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "firebase-test")])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=1))
        .sign(private_key, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.PEM).decode("ascii")


def _token(private_key, *, now: int, kid: str = "kid-1", alg: str = "RS256", **changes) -> str:
    header = {"alg": alg, "kid": kid, "typ": "JWT"}
    payload = {
        "sub": "uid-123",
        "aud": "gravity-authe",
        "iss": "https://securetoken.google.com/gravity-authe",
        "iat": now,
        "exp": now + 3600,
        "auth_time": now,
        "phone_number": "+918085810758",
        "firebase": {
            "sign_in_provider": "phone",
            "identities": {"phone": ["+918085810758"]},
        },
    }
    payload.update(changes)
    first = _b64(json.dumps(header, separators=(",", ":")).encode())
    second = _b64(json.dumps(payload, separators=(",", ":")).encode())
    signing_input = f"{first}.{second}".encode("ascii")
    signature = private_key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    return f"{first}.{second}.{_b64(signature)}"


class FakeResponse:
    def __init__(self, payload, *, status=200, headers=None):
        self.status = status
        self.headers = headers or {}
        self._body = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self, _limit=-1):
        return self._body


class FakeOpener:
    def __init__(self, cert_pem: str, *, disabled=False, valid_since="0"):
        self.cert_pem = cert_pem
        self.disabled = disabled
        self.valid_since = valid_since
        self.calls = []

    def __call__(self, request, timeout=0):
        self.calls.append((request.full_url, timeout))
        if request.full_url == GOOGLE_CERTS_URL:
            return FakeResponse({"kid-1": self.cert_pem}, headers={"Cache-Control": "public, max-age=3600"})
        body = json.loads(request.data.decode("utf-8"))
        if "idToken" not in body:
            raise AssertionError("missing idToken")
        return FakeResponse({"users": [{"localId": "uid-123", "disabled": self.disabled, "validSince": self.valid_since}]})


class FirebaseJwtVerifierTests(unittest.TestCase):
    def setUp(self):
        self.now = int(time.time())
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.cert = _certificate(self.key)
        self.settings = Settings.load(
            root_dir=ROOT,
            environ={
                "FIREBASE_PROJECT_ID": "gravity-authe",
                "FIREBASE_WEB_API_KEY": "test-api-key",
                "SECRET_KEY": TEST_SECRET,
            },
        )

    def verifier(self, **opener_kwargs):
        opener = FakeOpener(self.cert, **opener_kwargs)
        return FirebaseJwtVerifier(self.settings, opener=opener, clock=lambda: self.now), opener

    def test_valid_phone_token_verifies_signature_account_and_claims(self):
        verifier, opener = self.verifier()
        identity = verifier.verify(_token(self.key, now=self.now))
        self.assertEqual(identity.uid, "uid-123")
        self.assertEqual(identity.phone_number, "+918085810758")
        self.assertEqual(identity.sign_in_provider, "phone")
        self.assertEqual(len(opener.calls), 2)

    def test_expired_token_is_rejected_before_account_lookup(self):
        verifier, opener = self.verifier()
        token = _token(self.key, now=self.now, exp=self.now - 1)
        with self.assertRaises(InvalidFirebaseToken):
            verifier.verify(token)
        self.assertEqual(opener.calls, [])

    def test_wrong_signature_is_rejected(self):
        verifier, _opener = self.verifier()
        other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        with self.assertRaises(InvalidFirebaseToken):
            verifier.verify(_token(other, now=self.now))

    def test_wrong_algorithm_is_rejected(self):
        verifier, opener = self.verifier()
        with self.assertRaises(InvalidFirebaseToken):
            verifier.verify(_token(self.key, now=self.now, alg="HS256"))
        self.assertEqual(opener.calls, [])

    def test_disabled_account_is_rejected(self):
        verifier, _opener = self.verifier(disabled=True)
        with self.assertRaises(FirebaseAccountDisabled):
            verifier.verify(_token(self.key, now=self.now))

    def test_revoked_account_token_is_rejected(self):
        verifier, _opener = self.verifier(valid_since=str(self.now + 1))
        with self.assertRaises(InvalidFirebaseToken):
            verifier.verify(_token(self.key, now=self.now))

    def test_probe_only_fetches_public_signing_keys(self):
        verifier, opener = self.verifier()
        verifier.probe()
        self.assertEqual(len(opener.calls), 1)
        self.assertEqual(opener.calls[0][0], GOOGLE_CERTS_URL)


if __name__ == "__main__":
    unittest.main()
