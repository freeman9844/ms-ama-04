"""Container Apps 기본 인증(Easy Auth)이 넘기는 사용자 정보와 콘솔 권한.

Easy Auth는 로그인한 사용자의 ID 토큰 클레임을 `X-MS-CLIENT-PRINCIPAL`(base64 JSON)로 넘기고,
외부에서 들어온 같은 이름의 헤더는 지운다. 콘솔은 이 헤더만 믿고 역할(Entra 앱 역할)로 권한을 정한다.
"""

import base64
import binascii
import hashlib
import hmac
import json
import threading
from dataclasses import dataclass

CREDIT_OFFICER = "CreditOfficer"
CREDIT_MANAGER = "CreditManager"
AUDITOR = "Auditor"
PRINCIPAL_HEADER = "x-ms-client-principal"
DEMO_LOGIN_ID = "demo.officer"
DEMO_SESSION_COOKIE = "ama_demo_session"
DEMO_SESSION_TTL_S = 28800
LOGIN_CSRF_COOKIE = "ama_login_csrf"
LOGIN_CSRF_TTL_S = 3600
LOGIN_FAILURE_LIMIT = 10
LOGIN_FAILURE_WINDOW_S = 600
LOGIN_THROTTLE_MAX_CLIENTS = 4096

_ROLE_CLAIMS = {"roles", "http://schemas.microsoft.com/ws/2008/06/identity/claims/role"}
_OID_CLAIMS = ("http://schemas.microsoft.com/identity/claims/objectidentifier", "oid")
_DECIDERS = frozenset({CREDIT_OFFICER, CREDIT_MANAGER})


@dataclass(frozen=True)
class Principal:
    user_id: str
    name: str
    roles: frozenset[str]

    @property
    def can_view(self) -> bool:
        return bool(self.roles & (_DECIDERS | {AUDITOR}))

    @property
    def can_decide(self) -> bool:
        """승인·거절 결정과 신규 신청 제출."""
        return bool(self.roles & _DECIDERS)

    @property
    def can_restore(self) -> bool:
        """가명 토큰을 실명으로 복원해 보기. 감사자는 가명 그대로 본다."""
        return bool(self.roles & _DECIDERS)


def parse_principal(header: str | None) -> Principal | None:
    if not header:
        return None
    try:
        data = json.loads(base64.b64decode(header, validate=True))
    except (binascii.Error, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    claims = [c for c in data.get("claims") or [] if isinstance(c, dict)]

    def first(*types: str) -> str:
        return next((str(c.get("val")) for t in types for c in claims if c.get("typ") == t and c.get("val")), "")

    user_id = first(*_OID_CLAIMS)
    if not user_id:
        return None
    role_types = _ROLE_CLAIMS | {data.get("role_typ")}
    roles = frozenset(str(c["val"]) for c in claims if c.get("typ") in role_types and c.get("val"))
    name = first(data.get("name_typ") or "name", "name", "preferred_username") or user_id
    return Principal(user_id=user_id, name=name, roles=roles)


def csrf_token(key: bytes, user_id: str) -> str:
    """Easy Auth 세션 쿠키로 인증되므로 상태 변경 폼에는 사용자에 묶인 토큰을 함께 보낸다."""
    return hmac.new(key, f"csrf:{user_id}".encode(), hashlib.sha256).hexdigest()


def verify_csrf(key: bytes, user_id: str, token: str | None) -> bool:
    return bool(token) and hmac.compare_digest(csrf_token(key, user_id), token)


def login_csrf_token(key: bytes, nonce: str) -> str:
    """로그인 폼 토큰. 로그인 전이라 사용자가 없으므로, 로그인 화면이 심은 쿠키 값(nonce)에 묶는다(이중 제출).
    다른 사이트는 이 쿠키를 심을 수 없어 로그인 CSRF(공격자가 고른 세션으로 로그인시키기)를 막는다."""
    return csrf_token(key, f"login:{nonce}")


def verify_login_csrf(key: bytes, nonce: str | None, token: str | None) -> bool:
    return bool(nonce) and verify_csrf(key, f"login:{nonce}", token)


def _demo_signature(key: bytes, issued_at: int) -> str:
    return hmac.new(key, f"demo-login:{issued_at}".encode(), hashlib.sha256).hexdigest()


def demo_session_token(key: bytes, issued_at: int) -> str:
    """데모 로그인 장면용 세션 값. 인증이 아니라 '로그인했다'는 표시만 서명해 둔다(ADR-007)."""
    return f"{issued_at}.{_demo_signature(key, issued_at)}"


def verify_demo_session(key: bytes, token: str | None, now: int) -> bool:
    issued, _, signature = (token or "").partition(".")
    if not (issued.isascii() and issued.isdigit()) or len(issued) > 12 or not signature:
        return False
    issued_at = int(issued)
    return hmac.compare_digest(_demo_signature(key, issued_at), signature) and 0 <= now - issued_at < DEMO_SESSION_TTL_S


def demo_login_key(pseudonym_key: bytes, demo_password: str | None) -> bytes:
    """데모 세션 서명 키. 데모 비밀번호를 바꾸면 키가 달라져 이미 발급한 세션이 모두 끝난다.
    레플리카가 여러 개여도 같은 키를 쓰도록 가명처리 키에서 파생한다."""
    label = b"console-demo-login"
    if demo_password is not None:
        label += b":" + hashlib.sha256(demo_password.encode()).digest()
    return hmac.new(pseudonym_key, label, hashlib.sha256).digest()


def client_address(forwarded_for: str | None, peer: str | None) -> str:
    """로그인 시도 제한에 쓰는 클라이언트 주소. App Gateway 뒤에서는 X-Forwarded-For 첫 주소(포트 제외), 없으면 직접 연결한 주소.
    App Gateway 재작성 규칙(client-ip)이 이 머리글을 게이트웨이가 본 주소로 덮어쓰므로 클라이언트가 첫 주소를 고를 수 없다."""
    first = (forwarded_for or "").split(",", 1)[0].strip()
    if first.startswith("["):
        first = first[1:].split("]", 1)[0]
    elif first.count(":") == 1:
        first = first.split(":", 1)[0]
    return first or peer or "unknown"


class LoginThrottle:
    """데모 비밀번호 대입 방지. 클라이언트별로 최근 window_s초의 실패가 limit번이면 그 동안 로그인을 막는다.
    프로세스 메모리라 레플리카 하나(maxReplicas 1)를 전제하고, 기억하는 클라이언트 수는 max_clients로 묶는다."""

    def __init__(self, limit: int = LOGIN_FAILURE_LIMIT, window_s: float = LOGIN_FAILURE_WINDOW_S,
                 max_clients: int = LOGIN_THROTTLE_MAX_CLIENTS):
        self.limit, self.window_s, self.max_clients = limit, window_s, max_clients
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, client: str, now: float) -> list[float]:
        return [t for t in self._failures.get(client, ()) if 0 <= now - t < self.window_s]

    def blocked(self, client: str, now: float) -> bool:
        with self._lock:
            return len(self._recent(client, now)) >= self.limit

    def fail(self, client: str, now: float) -> None:
        with self._lock:
            if client not in self._failures and len(self._failures) >= self.max_clients:
                for key in [k for k in self._failures if not self._recent(k, now)]:
                    del self._failures[key]
                if len(self._failures) >= self.max_clients:
                    del self._failures[min(self._failures, key=lambda k: self._failures[k][-1])]
            self._failures[client] = [*self._recent(client, now), now][-self.limit:]

    def clear(self, client: str) -> None:
        with self._lock:
            self._failures.pop(client, None)


def safe_next(target: str | None) -> str:
    """로그인 뒤 돌아갈 곳은 이 콘솔 안의 경로만 허용한다(열린 리디렉션 방지)."""
    if (
        not target
        or not target.startswith("/")
        or target.startswith(("//", "/\\"))
        or "\r" in target
        or "\n" in target
        or target.split("?", 1)[0] == "/login"
    ):
        return "/"
    return target
