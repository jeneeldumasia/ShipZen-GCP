import os
import logging
import hashlib
from dataclasses import dataclass, field
from typing import Optional
import asyncio

import httpx
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from cachetools import TTLCache
from collections import defaultdict
import threading

logger = logging.getLogger(__name__)

GITHUB_ENABLED = (
    os.getenv("GITHUB_ENABLED", "false").lower() == "true" or
    os.getenv("SHIPZEN_GITHUB_ENABLED", "false").lower() == "true" or
    bool(os.getenv("SHIPZEN_OAUTH_CLIENT_ID")) or
    bool(os.getenv("OAUTH_CLIENT_ID"))
)

def _csv_env(name: str) -> set:
    return {v.strip().lower() for v in os.getenv(name, "").split(",") if v.strip()}


# GitHub logins allowed to use the platform. Anyone with a GitHub account could
# previously sign in, create projects and run builds on the cluster.
ALLOWED_GITHUB_USERS = _csv_env("ALLOWED_GITHUB_USERS")
# Fail closed: an empty allowlist lets everyone in only in local development
# (ENVIRONMENT=development). Anywhere else, including when ENVIRONMENT is unset,
# it lets nobody in, so losing the variable can't open the platform to the world.
OPEN_SIGNUP = os.getenv("ENVIRONMENT", "production") == "development"


# Reusable httpx.AsyncClient singleton to avoid per-request overhead
_http_client = httpx.AsyncClient(
    limits=httpx.Limits(max_connections=100, max_keepalive_connections=20),
    timeout=30.0
)

_bearer = HTTPBearer(auto_error=False)

# Reduce token cache TTL from 5 minutes to 60 seconds
# to minimize the window where revoked access remains valid
_token_cache = TTLCache(maxsize=1000, ttl=60)
_user_to_cache_keys = defaultdict(set)
_cache_lock = threading.Lock()


def evict_user_token_cache(user_id: str):
    """Instantly evicts all cached tokens for a user when roles/permissions change."""
    with _cache_lock:
        keys_to_remove = _user_to_cache_keys.pop(user_id, set())
        for k in keys_to_remove:
            _token_cache.pop(k, None)
        for k, u in list(_token_cache.items()):
            if getattr(u, 'user_id', None) == user_id:
                _token_cache.pop(k, None)
        logger.info(f"Evicted auth token cache for user {user_id}")


# Circuit breaker state for GitHub API
# Protected by _github_cb_lock — async handlers run concurrently and can race.
_github_cb_lock = threading.Lock()
_github_cb_failures = 0
_github_cb_last_failure = 0.0
_github_cb_open = False


@dataclass
class User:
    user_id: str
    role: str = 'user'
    # The user's own GitHub token, used to check which repositories they can
    # read (github_access.py). Never logged or returned (repr=False).
    github_token: Optional[str] = field(default=None, repr=False, compare=False)
    # Suspended by an admin: every authenticated request is refused.
    suspended: bool = False

    @property
    def is_admin(self) -> bool:
        return self.role == 'admin'


def _refuse_suspended(user: User) -> User:
    if user.suspended:
        from security_events import record
        record("suspended_signin")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your ShipZen account is suspended. Contact a platform admin.",
        )
    return user


async def get_current_user_from_token(token: str) -> User:
    return await get_current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token))


async def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
) -> User:
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authorization header missing",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = credentials.credentials

    # Local Dev Bypass: needs ENABLE_LOCAL_STUB_AUTH=true AND ENVIRONMENT explicitly
    # "development". An unset ENVIRONMENT used to count as development here.
    if token == "stub-token":
        if os.getenv("ENABLE_LOCAL_STUB_AUTH", "false").lower() != "true" or os.getenv("ENVIRONMENT") != "development":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Stub authentication is disabled.",
            )

        from database import get_or_create_user

        db_user = await asyncio.to_thread(get_or_create_user, "local-dev-user", "local-dev@example.com")
        user = User(user_id="local-dev-user", role=db_user["role"], suspended=bool(db_user.get("suspended")))
        cache_key = hashlib.sha256(token.encode()).hexdigest()
        with _cache_lock:
            _token_cache[cache_key] = user
            _user_to_cache_keys[user.user_id].add(cache_key)
        return _refuse_suspended(user)

    if not GITHUB_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication is not configured. Set GITHUB_ENABLED=true.",
        )

    # Fix 12: Token cache key is the raw bearer token, hash it
    cache_key = hashlib.sha256(token.encode()).hexdigest()

    # Check cache
    with _cache_lock:
        if cache_key in _token_cache:
            return _refuse_suspended(_token_cache[cache_key])

    # Verify token with GitHub
    
    # Circuit breaker logic for GitHub API
    global _github_cb_failures, _github_cb_last_failure, _github_cb_open
    import time

    with _github_cb_lock:
        cb_open = _github_cb_open
        cb_last_failure = _github_cb_last_failure

    if cb_open:
        if time.time() - cb_last_failure < 30:
            raise HTTPException(
                status_code=503, detail="Auth service temporarily unavailable (circuit breaker open)")
        else:
            # Half-open state: let one request through to test
            with _github_cb_lock:
                _github_cb_open = False

    try:
        resp = await _http_client.get(
            "https://api.github.com/user",
            headers={"Authorization": f"Bearer {token}",
                     "Accept": "application/vnd.github+json"},
            timeout=5
        )
        if resp.status_code != 200:
            # Every non-200 used to be reported as "Invalid GitHub token", which
            # hid rate limiting and GitHub outages behind a misleading 401.
            remaining = resp.headers.get("X-RateLimit-Remaining")
            logger.warning(
                f"GitHub /user returned {resp.status_code} "
                f"(rate-limit remaining={remaining}): {resp.text[:200]}")
            if resp.status_code == 401:
                from security_events import record
                record("token_invalid")
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="GitHub token is invalid, expired or revoked. Sign in again.",
                )
            if resp.status_code in (403, 429) and remaining == "0":
                raise HTTPException(
                    status_code=503,
                    detail="GitHub API rate limit reached for this account; try again shortly.",
                    headers={"Retry-After": resp.headers.get("Retry-After", "60")},
                )
            raise HTTPException(
                status_code=503,
                detail=f"GitHub returned {resp.status_code} while checking your sign-in; try again.",
            )

        gh_user = resp.json()
        # Fetch emails because primary email might be private
        email_resp = await _http_client.get(
            "https://api.github.com/user/emails",
            headers={"Authorization": f"Bearer {token}",
                     "Accept": "application/vnd.github+json"},
            timeout=5
        )
        # Only an address GitHub has verified counts: ADMIN_EMAILS grants
        # admin, and GitHub lets anyone add an unverified address to an account.
        email = None
        if email_resp.status_code == 200:
            for e in email_resp.json():
                if e.get("primary") and e.get("verified"):
                    email = e.get("email")
                    break

        user_info = {
            "id": str(gh_user["id"]),
            "login": gh_user["login"],
            "email": email,
        }
        on_allowlist = not ((ALLOWED_GITHUB_USERS or not OPEN_SIGNUP)
                            and user_info["login"].lower() not in ALLOWED_GITHUB_USERS)
    except httpx.RequestError as e:
        logger.error(f"GitHub API request failed: {e}")
        # Update circuit breaker state atomically
        with _github_cb_lock:
            _github_cb_failures += 1
            _github_cb_last_failure = time.time()
            if _github_cb_failures >= 5:
                _github_cb_open = True
                logger.warning("GitHub API circuit breaker opened")

        raise HTTPException(
            status_code=503, detail="Auth service unavailable")

    # Reset circuit breaker on success — clear failure count AND stale timestamp
    with _github_cb_lock:
        _github_cb_failures = 0
        _github_cb_last_failure = 0.0
        _github_cb_open = False

    invitation = None
    if not on_allowlist:
        # Not on the static list: an admin may have invited them (0016).
        from database import find_access_invitation
        try:
            invitation = await asyncio.to_thread(
                find_access_invitation, user_info["id"], user_info["login"], user_info["email"])
        except Exception as e:
            logger.error(f"Invitation lookup failed for '{user_info['login']}': {e}")
            raise HTTPException(status_code=503, detail="Couldn't check your access; try again.")
        if not invitation:
            logger.warning(f"Rejected sign-in from GitHub user '{user_info['login']}' "
                           f"(not in ALLOWED_GITHUB_USERS and no invitation)")
            from security_events import record
            record("signin_rejected")
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This ShipZen instance is invite-only. Your GitHub account hasn't been invited.",
            )
    from database import get_or_create_user
    db_user = await asyncio.to_thread(get_or_create_user, user_info["id"], user_info["email"], user_info["login"])
    if invitation and not invitation.get("accepted_by"):
        from database import accept_invitation
        role = await asyncio.to_thread(accept_invitation, invitation["id"], user_info["id"])
        if role:
            db_user = {**db_user, "role": role}
        logger.info(f"GitHub user '{user_info['login']}' accepted invitation {invitation['id']}")
    user = User(user_id=user_info["id"], role=db_user["role"], github_token=token,
                suspended=bool(db_user.get("suspended")))
    with _cache_lock:
        _token_cache[cache_key] = user
        _user_to_cache_keys[user.user_id].add(cache_key)
    return _refuse_suspended(user)
