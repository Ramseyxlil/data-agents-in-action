"""A tiny local identity provider: sign-in and on-behalf-of tokens.

A real company uses an identity provider such as Microsoft Entra ID.
This one is a few dozen lines of standard library, so you can see
every step. Its tokens are shaped like JWTs, three base64url parts:

    header.payload.signature

The header and payload are plain JSON anyone can read. The signature
is an HMAC-SHA256 of the first two parts, made with KORA_SIGNING_KEY.
Change one character of the payload and the signature no longer
matches, so a token can be read by anyone but forged by no one who
lacks the key.
"""

import base64
import hashlib
import hmac
import json
import os
import time

import duckdb

# Who a token is for. A sign-in token lets you talk to the agent. A
# data token lets the agent read data for you, and nothing else.
AGENT_AUDIENCE = "kora-agent"
DATA_AUDIENCE = "kora-data"
DATA_SCOPE = "data.read"

# Sign-in lasts an hour. The data token is narrower, so it lives for
# less time too: if one leaks, it is useless ten minutes later.
SIGN_IN_SECONDS = 60 * 60
DATA_TOKEN_SECONDS = 10 * 60

HEADER = {"alg": "HS256", "typ": "JWT"}


class TokenError(Exception):
    """A token failed a check. The message says which one."""


class MissingSigningKey(Exception):
    """KORA_SIGNING_KEY is not in .env."""


def signing_key():
    """The secret that signs every token, read from .env."""
    key = os.getenv("KORA_SIGNING_KEY")
    if not key:
        raise MissingSigningKey(
            "KORA_SIGNING_KEY is not set. Add it to your .env file "
            "(see .env.example).")
    return key.encode("utf-8")


def b64encode(data):
    """URL-safe base64 with the padding dropped, as JWTs use."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64decode(text):
    """Undo b64encode, putting the padding back first."""
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def to_part(value):
    """One JSON value as one base64url token part."""
    text = json.dumps(value, separators=(",", ":"), sort_keys=True)
    return b64encode(text.encode("utf-8"))


def signature(signed_part):
    """The HMAC-SHA256 signature of header.payload."""
    digest = hmac.new(signing_key(), signed_part.encode("ascii"),
                      hashlib.sha256).digest()
    return b64encode(digest)


def encode(claims):
    """Sign a set of claims into a token."""
    signed_part = f"{to_part(HEADER)}.{to_part(claims)}"
    return f"{signed_part}.{signature(signed_part)}"


def read_claims(token):
    """The payload WITHOUT checking anything. For display only."""
    # Handy for printing who a token says it is. Never use this to
    # decide what someone may see. That is what verify() is for.
    return json.loads(b64decode(token.split(".")[1]))


def find_person(user_id, db_path):
    """Look someone up in Kora's app_users table by first name."""
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        row = con.execute(
            "SELECT display_name, role, region_scope FROM app_users "
            "WHERE lower(display_name) = lower(?)",
            [user_id]).fetchone()
        all_regions = [name for (name,) in con.execute(
            "SELECT region_name FROM regions ORDER BY region_id"
        ).fetchall()]
    finally:
        con.close()
    if row is None:
        raise TokenError(f"No Kora app user called {user_id!r}.")
    name, role, scope = row
    regions = all_regions if scope == "ALL" else [scope]
    return {"sub": name.lower(), "name": name, "role": role,
            "regions": regions}


# Listing 3.7: signing in and checking a token
def sign_in(user_id, db_path=None, now=None):
    """Sign someone in. Returns a token for talking to the agent."""
    if db_path is None:
        from kora.config import resolve_db_path
        db_path = resolve_db_path()
    now = int(time.time() if now is None else now)
    claims = find_person(user_id, db_path)
    claims.update(aud=AGENT_AUDIENCE, iat=now,
                  exp=now + SIGN_IN_SECONDS)
    return encode(claims)


def verify(token, audience, now=None):
    """Check signature, expiry and audience. Returns the claims."""
    parts = token.split(".") if isinstance(token, str) else []
    if len(parts) != 3:
        raise TokenError("not a token: expected header.payload."
                         "signature")
    head, body, sig = parts
    # Compare in constant time, so the time taken leaks nothing about
    # how much of a forged signature was right.
    if not hmac.compare_digest(sig, signature(f"{head}.{body}")):
        raise TokenError("bad signature: the token was changed, or "
                         "signed with a different key")
    if json.loads(b64decode(head)) != HEADER:
        raise TokenError("unexpected header: only HS256 is accepted")
    claims = json.loads(b64decode(body))
    now = int(time.time() if now is None else now)
    if claims.get("exp", 0) <= now:
        raise TokenError(f"expired: token for {claims.get('sub')} "
                         f"ran out {now - claims.get('exp', 0)}s ago")
    if claims.get("aud") != audience:
        raise TokenError(f"wrong audience: token is for "
                         f"{claims.get('aud')!r}, this needs "
                         f"{audience!r}")
    return claims


# Listing 3.8: the on-behalf-of exchange
def exchange_on_behalf_of(sign_in_token, audience=DATA_AUDIENCE,
                          scope=DATA_SCOPE, now=None):
    """Trade a sign-in token for a narrower data token, same person."""
    # This mirrors the on-behalf-of flow in Microsoft Entra ID. The
    # agent shows the person's sign-in token and gets back a token for
    # the data source that still names the person, so the data source
    # can apply that person's access rules, not the agent's.
    claims = verify(sign_in_token, AGENT_AUDIENCE, now)
    now = int(time.time() if now is None else now)
    data_claims = {
        "sub": claims["sub"], "name": claims["name"],
        "role": claims["role"], "regions": claims["regions"],
        "aud": audience, "scope": scope,
        # The authorized party: who is acting for the person.
        "azp": AGENT_AUDIENCE,
        "iat": now,
        # Never outlive the sign-in it came from.
        "exp": min(now + DATA_TOKEN_SECONDS, claims["exp"]),
    }
    return encode(data_claims)
