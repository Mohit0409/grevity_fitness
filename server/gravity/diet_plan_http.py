from __future__ import annotations

from email.utils import formatdate
from http import HTTPStatus
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .admin import AdminCsrfInvalid, AdminForbidden, AdminSessionInvalid
from .diet_nutrition import DietInputError
from .diet_plan import (
    BCA_IMAGE_MAX_BYTES,
    CSRF_COOKIE,
    DietPlanConflict,
    DietPlanCsrfInvalid,
    DietPlanNotFound,
    DietPlanRateLimited,
    DietPlanUnavailable,
    DietPlanVerificationError,
)


DIET_JSON_LIMIT = 16_384
ACCESS_HEADER = "X-Diet-Access"


def _json(handler: Any, status: HTTPStatus, payload: dict[str, object], request_id: str, send_body: bool, *, headers=None) -> HTTPStatus:
    handler._json_response(status, payload, request_id=request_id, send_body=send_body, headers=headers)
    return status


def _service(handler: Any):
    return handler.server.diet_plan_service


def _file(handler: Any, filename: str, data: bytes, content_type: str, request_id: str, send_body: bool) -> HTTPStatus:
    handler.send_response(HTTPStatus.OK)
    handler._security_headers(request_id)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Disposition", f'attachment; filename="{filename}"')
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    if send_body:
        handler.wfile.write(data)
    return HTTPStatus.OK


def _single_header(handler: Any, name: str) -> str:
    values = handler.headers.get_all(name, [])
    return values[0] if len(values) == 1 else ""


def _public_mutation(handler: Any) -> None:
    header = _single_header(handler, "X-Diet-CSRF-Token")
    if getattr(handler, "_cors_origin", None):
        # The paid page's own website: its browser cannot send our cookie, so the signed,
        # short-lived token in the header (fetched from /api/diet/token) is checked alone.
        _service(handler).verify_csrf(header, header)
        return
    if not handler._same_origin():
        raise DietPlanCsrfInvalid("Origin verification failed")
    _service(handler).verify_csrf(header, handler._cookie_value(CSRF_COOKIE))


def _token(handler: Any, request_id: str, send_body: bool) -> HTTPStatus:
    handler._require_empty_body()
    issue = _service(handler).issue_csrf()
    now = int(_service(handler).clock())
    attributes = (
        f"Path=/; Max-Age={max(0, issue.expires_at - now)}; "
        f"Expires={formatdate(issue.expires_at, usegmt=True)}; SameSite=Strict"
    )
    if handler.server.settings.production and not handler._local_loopback_request():
        attributes += "; Secure"
    return _json(
        handler,
        HTTPStatus.OK,
        {"csrfToken": issue.token, "expiresAt": issue.expires_at},
        request_id,
        send_body,
        headers=[("Set-Cookie", f"{CSRF_COOKIE}={issue.token}; {attributes}")],
    )


def _create(handler: Any, request_id: str, send_body: bool) -> HTTPStatus:
    _public_mutation(handler)
    payload = handler._json_body(maximum=DIET_JSON_LIMIT)
    result = _service(handler).start(
        payload,
        idempotency_key=_single_header(handler, "Idempotency-Key"),
        remote_addr=handler._client_ip(),
    )
    status = HTTPStatus.OK if result.get("kind") == "review" or result.get("replayed") else HTTPStatus.CREATED
    return _json(handler, status, result, request_id, send_body)


def _read_bca(handler: Any, request_id: str, send_body: bool) -> HTTPStatus:
    _public_mutation(handler)
    content_type = handler.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
    if content_type not in {"image/jpeg", "image/png"}:
        raise DietInputError({"report": "Upload the report as a JPG or PNG image"})
    image = handler._raw_body(maximum=BCA_IMAGE_MAX_BYTES)
    result = _service(handler).read_bca(image, remote_addr=handler._client_ip())
    return _json(handler, HTTPStatus.OK, result, request_id, send_body, headers=[("Cache-Control", "no-store")])


def _buyer_action(handler: Any, action: str, request_id: str, send_body: bool) -> HTTPStatus:
    token = _single_header(handler, ACCESS_HEADER)
    service = _service(handler)
    if action == "view":
        return _json(handler, HTTPStatus.OK, {"order": service.get(token)}, request_id, send_body)
    if action == "pdf":
        filename, data = service.pdf(token)
        return _file(handler, filename, data, "application/pdf", request_id, send_body)
    _public_mutation(handler)
    if action == "verify":
        payload = handler._json_body(maximum=DIET_JSON_LIMIT)
        order = service.verify(
            token,
            order_id=str(payload.get("razorpayOrderId", "")),
            payment_id=str(payload.get("razorpayPaymentId", "")),
            signature=str(payload.get("razorpaySignature", "")),
        )
    else:
        handler._require_empty_body()
        order = {
            "failed": service.report_failure,
            "check-payment": service.check_payment,
            "retry": service.retry,
            "hindi": service.translate_hindi,
        }[action](token)
    return _json(handler, HTTPStatus.OK, {"order": order}, request_id, send_body)


def _admin_session(handler: Any):
    token = handler._cookie_value(handler.server.settings.admin_session_cookie_name)
    return handler.server.admin_service.resolve_session(token)


def _admin_mutation(handler: Any):
    session = _admin_session(handler)
    if not handler._same_origin():
        raise AdminCsrfInvalid("Administrator origin verification failed")
    values = handler.headers.get_all("X-CSRF-Token", [])
    if len(values) != 1:
        raise AdminCsrfInvalid("Administrator CSRF verification failed")
    handler.server.admin_service.verify_csrf(
        session, values[0], handler._cookie_value(handler.server.settings.admin_csrf_cookie_name)
    )
    return session


def _admin(handler: Any, parts: list[str], request_id: str, send_body: bool) -> HTTPStatus | None:
    service = _service(handler)
    method = handler.command
    query = parse_qs(urlsplit(handler.path).query)
    if not parts:
        if method not in {"GET", "HEAD"}:
            return handler._method_not_allowed({"GET", "HEAD"}, request_id, send_body)
        try:
            limit = int(query.get("limit", ["100"])[0])
        except ValueError:
            limit = 100
        orders = service.admin_list(
            _admin_session(handler),
            status=query.get("status", [""])[0].strip(),
            query=query.get("q", [""])[0],
            limit=limit,
        )
        return _json(handler, HTTPStatus.OK, {"orders": orders}, request_id, send_body)
    head = parts[0]
    if len(parts) == 1 and head == "summary":
        if method not in {"GET", "HEAD"}:
            return handler._method_not_allowed({"GET", "HEAD"}, request_id, send_body)
        return _json(handler, HTTPStatus.OK, {"summary": service.admin_summary(_admin_session(handler))}, request_id, send_body)
    if len(parts) == 1 and head == "export.csv":
        if method not in {"GET", "HEAD"}:
            return handler._method_not_allowed({"GET", "HEAD"}, request_id, send_body)
        data = service.admin_export_csv(_admin_session(handler))
        return _file(handler, "diet-plan-sales.csv", data, "text/csv; charset=utf-8", request_id, send_body)
    if len(parts) == 1 and head == "reconcile":
        if method != "POST":
            return handler._method_not_allowed({"POST"}, request_id, send_body)
        session = _admin_mutation(handler)
        handler._require_empty_body()
        return _json(handler, HTTPStatus.OK, {"result": service.admin_reconcile(session)}, request_id, send_body)
    if len(parts) == 1 and head == "planner-pass":
        if method != "POST":
            return handler._method_not_allowed({"POST"}, request_id, send_body)
        session = _admin_mutation(handler)
        handler._require_empty_body()
        return _json(handler, HTTPStatus.OK, service.admin_planner_pass(session), request_id, send_body)
    if head == "reviews":
        if len(parts) == 1:
            if method not in {"GET", "HEAD"}:
                return handler._method_not_allowed({"GET", "HEAD"}, request_id, send_body)
            reviews = service.admin_reviews(_admin_session(handler), status=query.get("status", [""])[0].strip())
            return _json(handler, HTTPStatus.OK, {"reviews": reviews}, request_id, send_body)
        if len(parts) == 2:
            if method != "PATCH":
                return handler._method_not_allowed({"PATCH"}, request_id, send_body)
            session = _admin_mutation(handler)
            payload = handler._json_body(maximum=DIET_JSON_LIMIT)
            result = service.admin_review_status(session, parts[1], payload.get("status"))
            return _json(handler, HTTPStatus.OK, {"review": result}, request_id, send_body)
        return None
    order_id = head
    if len(parts) == 1:
        if method not in {"GET", "HEAD"}:
            return handler._method_not_allowed({"GET", "HEAD"}, request_id, send_body)
        return _json(handler, HTTPStatus.OK, {"order": service.admin_detail(_admin_session(handler), order_id)}, request_id, send_body)
    if len(parts) == 2 and parts[1] == "pdf":
        if method not in {"GET", "HEAD"}:
            return handler._method_not_allowed({"GET", "HEAD"}, request_id, send_body)
        filename, data = service.admin_pdf(_admin_session(handler), order_id)
        return _file(handler, filename, data, "application/pdf", request_id, send_body)
    if len(parts) == 2 and parts[1] in {"retry", "reissue-link"}:
        if method != "POST":
            return handler._method_not_allowed({"POST"}, request_id, send_body)
        session = _admin_mutation(handler)
        handler._require_empty_body()
        if parts[1] == "retry":
            return _json(handler, HTTPStatus.OK, {"order": service.admin_retry(session, order_id)}, request_id, send_body)
        return _json(handler, HTTPStatus.OK, service.admin_reissue_link(session, order_id), request_id, send_body)
    if len(parts) == 2 and parts[1] == "refund":
        if method != "PATCH":
            return handler._method_not_allowed({"PATCH"}, request_id, send_body)
        session = _admin_mutation(handler)
        payload = handler._json_body(maximum=DIET_JSON_LIMIT)
        order = service.admin_set_refund(session, order_id, payload.get("refundStatus"), payload.get("refundReference"))
        return _json(handler, HTTPStatus.OK, {"order": order}, request_id, send_body)
    return None


BUYER_ROUTES = {
    "/api/diet/order": ("view", {"GET", "HEAD"}),
    "/api/diet/order/pdf": ("pdf", {"GET", "HEAD"}),
    "/api/diet/order/verify": ("verify", {"POST"}),
    "/api/diet/order/failed": ("failed", {"POST"}),
    "/api/diet/order/check-payment": ("check-payment", {"POST"}),
    "/api/diet/order/retry": ("retry", {"POST"}),
    "/api/diet/order/hindi": ("hindi", {"POST"}),
}


def handle_diet_plan_request(handler: Any, path: str, request_id: str, send_body: bool) -> HTTPStatus | None:
    try:
        if path == "/api/diet/config":
            if handler.command in {"GET", "HEAD"}:
                return _json(handler, HTTPStatus.OK, _service(handler).public_config(), request_id, send_body)
            return handler._method_not_allowed({"GET", "HEAD"}, request_id, send_body)
        if path == "/api/diet/token":
            if handler.command in {"GET", "HEAD"}:
                return _token(handler, request_id, send_body)
            return handler._method_not_allowed({"GET", "HEAD"}, request_id, send_body)
        if path == "/api/diet/planner-pass":
            if handler.command in {"GET", "HEAD"}:
                expires = _service(handler).verify_planner_pass(_single_header(handler, "X-Staff-Pass"))
                return _json(handler, HTTPStatus.OK, {"valid": True, "expiresAt": expires}, request_id, send_body)
            return handler._method_not_allowed({"GET", "HEAD"}, request_id, send_body)
        if path == "/api/diet/bca/read":
            if handler.command == "POST":
                return _read_bca(handler, request_id, send_body)
            return handler._method_not_allowed({"POST"}, request_id, send_body)
        if path == "/api/diet/orders":
            if handler.command == "POST":
                return _create(handler, request_id, send_body)
            return handler._method_not_allowed({"POST"}, request_id, send_body)
        if path in BUYER_ROUTES:
            action, methods = BUYER_ROUTES[path]
            if handler.command not in methods:
                return handler._method_not_allowed(methods, request_id, send_body)
            return _buyer_action(handler, action, request_id, send_body)
        prefix = "/api/admin/diet-plans"
        if path == prefix or path.startswith(prefix + "/"):
            suffix = path.removeprefix(prefix).strip("/")
            return _admin(handler, suffix.split("/") if suffix else [], request_id, send_body)
        return None
    except DietInputError as error:
        return _json(handler, HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "diet_validation", "fields": error.fields}, request_id, send_body)
    except DietPlanUnavailable:
        return _json(handler, HTTPStatus.SERVICE_UNAVAILABLE, {"error": "diet_unavailable"}, request_id, send_body)
    except DietPlanNotFound:
        return _json(handler, HTTPStatus.NOT_FOUND, {"error": "diet_not_found"}, request_id, send_body)
    except DietPlanConflict as error:
        return _json(handler, HTTPStatus.CONFLICT, {"error": "diet_conflict", "message": str(error)}, request_id, send_body)
    except DietPlanVerificationError:
        return _json(handler, HTTPStatus.BAD_REQUEST, {"error": "payment_verification_failed"}, request_id, send_body)
    except DietPlanRateLimited as error:
        return _json(
            handler, HTTPStatus.TOO_MANY_REQUESTS, {"error": "diet_rate_limited"}, request_id, send_body,
            headers=[("Retry-After", str(error.retry_after))],
        )
    except (DietPlanCsrfInvalid, AdminCsrfInvalid, AdminForbidden):
        return _json(handler, HTTPStatus.FORBIDDEN, {"error": "forbidden"}, request_id, send_body)
    except AdminSessionInvalid:
        return _json(handler, HTTPStatus.UNAUTHORIZED, {"error": "admin_unauthenticated"}, request_id, send_body)
