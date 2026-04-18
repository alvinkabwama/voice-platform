# auth.py
# ─────────────────────────────────────────────────────────────────────────────
# Handles password hashing and JWT token creation/verification.
#
# PASSWORD HASHING
#   We never store plain-text passwords. When a user is created, their password
#   is run through bcrypt (a one-way hashing algorithm) and only the hash is
#   stored. On login we hash the attempt and compare hashes — if they match,
#   the password is correct. You cannot reverse a hash to get the original.
#
# JWT TOKENS (JSON Web Tokens)
#   After a successful login, we issue a JWT token to the client. The token is
#   a signed string that encodes the user's ID, org ID, and roles. The client
#   sends it back with every API request in the Authorization header. We verify
#   the signature to trust it — no database lookup needed on every request.
#
#   Token structure:  header.payload.signature
#   Payload contains: sub (user_id), org_id, org_role, user_role, exp (expiry)
# ─────────────────────────────────────────────────────────────────────────────

from datetime import datetime, timedelta, timezone
from jose import jwt, JWTError
from passlib.context import CryptContext
from app.config import settings

# CryptContext sets up bcrypt as our hashing scheme.
# deprecated="auto" means older hashing schemes are automatically upgraded.
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(password: str) -> str:
    """
    Takes a plain-text password and returns a bcrypt hash.
    Used when creating a new user (e.g. in the seed script).
    """
    return pwd_context.hash(password)


def verify_password(plain: str, hashed: str) -> bool:
    """
    Checks whether a plain-text password matches a stored hash.
    Returns True if they match, False otherwise.
    Used during login to validate the submitted password.
    """
    return pwd_context.verify(plain, hashed)


def create_token(user_id: str, org_id: str, org_role: str, user_role: str) -> str:
    """
    Creates a short-lived JWT access token (24 h) encoding the user's identity.
    Sent in the Authorization header with every API request.

    org_role: "admin" = Octech (sees everything), "client" = bank (sees only their data)
    user_role: "admin" or "analyst" — controls what actions they can perform within their org
    """
    payload = {
        "sub": user_id,
        "org_id": org_id,
        "org_role": org_role,
        "user_role": user_role,
        "type": "access",
        # timezone-aware UTC required by Python 3.12+
        "exp": datetime.now(timezone.utc) + timedelta(hours=24),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm="HS256")


def create_refresh_token(user_id: str) -> str:
    """
    Creates a long-lived refresh token (7 days) containing only the user ID.

    The refresh token is used exclusively by POST /auth/refresh to obtain a new
    access token without the user logging in again. It intentionally carries no
    roles or org data — those are re-read from the DB on refresh so permission
    changes take effect within one refresh cycle.
    """
    payload = {
        "sub": user_id,
        "type": "refresh",
        "exp": datetime.now(timezone.utc) + timedelta(days=7),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm="HS256")


def decode_token(token: str) -> dict:
    """
    Verifies a JWT access token's signature and returns the decoded payload dict.
    Raises ValueError if the token is invalid, tampered with, or expired.
    """
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=["HS256"])
        # Reject refresh tokens presented as access tokens
        if payload.get("type") == "refresh":
            raise ValueError("Refresh token cannot be used as an access token")
        return payload
    except JWTError:
        raise ValueError("Invalid or expired token")


def decode_refresh_token(token: str) -> dict:
    """
    Verifies a refresh token and returns its payload.
    Raises ValueError if invalid, expired, or if an access token is passed instead.
    """
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=["HS256"])
        if payload.get("type") != "refresh":
            raise ValueError("Token is not a refresh token")
        return payload
    except JWTError:
        raise ValueError("Invalid or expired refresh token")
