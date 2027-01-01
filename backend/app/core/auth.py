"""Who is asking: checks the sign-in token that Supabase gave the website.

With SUPABASE_URL set, every request needs "Authorization: Bearer <token>", and the owner is
the id inside it. Without it there is no sign-in: everyone is the person at this computer.
Only Supabase's public keys are used, so no secret is stored here.

Run standalone to self-check:  python -m app.core.auth
"""

from __future__ import annotations

import os
from functools import lru_cache

import jwt

from app.core import store


class NotSignedIn(Exception):
    pass


class CannotCheck(Exception):
    """Supabase's public keys could not be fetched, so nobody can be let in or turned away."""


@lru_cache(maxsize=2)
def _keys(url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(f"{url}/auth/v1/.well-known/jwks.json", lifespan=3600, timeout=10)


def owner(authorization: str | None) -> str:
    """The owner id for an Authorization header. Raises NotSignedIn or CannotCheck."""
    url = (os.environ.get("SUPABASE_URL") or "").strip().rstrip("/")
    if not url:
        return store.LOCAL
    kind, _, token = (authorization or "").partition(" ")
    if kind.lower() != "bearer" or not token:
        raise NotSignedIn("Please sign in.")
    try:
        key = _keys(url).get_signing_key_from_jwt(token).key
        return jwt.decode(token, key, algorithms=["ES256"], audience="authenticated", issuer=f"{url}/auth/v1",
                          leeway=30, options={"require": ["exp", "sub", "aud", "iss"]})["sub"]
    except jwt.PyJWKClientConnectionError as e:
        raise CannotCheck("Sign-in can't be checked right now. Try again in a moment.") from e
    except jwt.PyJWTError as e:
        raise NotSignedIn("Your sign-in is no longer valid. Sign out, then sign in again.") from e


# ---------------------------------------------------------------- self-check

def _self_check() -> None:
    import time
    from types import SimpleNamespace

    from cryptography.hazmat.primitives.asymmetric import ec

    ours, other = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    url, real, before = "https://example.test", globals()["_keys"], os.environ.get("SUPABASE_URL")
    good = {"sub": "person-1", "aud": "authenticated", "iss": f"{url}/auth/v1", "exp": time.time() + 60}

    def token(key=ours, alg="ES256", **change):
        return "Bearer " + jwt.encode({k: v for k, v in {**good, **change}.items() if v is not None}, key, alg)

    def refused(header, error=NotSignedIn):
        try:
            owner(header)
        except error:
            return
        raise AssertionError(f"accepted: {header}")

    try:
        os.environ["SUPABASE_URL"] = ""
        assert owner(None) == owner("Bearer anything") == store.LOCAL
        os.environ["SUPABASE_URL"] = url + "/"
        globals()["_keys"] = lambda _: SimpleNamespace(
            get_signing_key_from_jwt=lambda t: (jwt.get_unverified_header(t), SimpleNamespace(key=ours.public_key()))[1])
        assert owner(token()) == "person-1"
        for bad in (None, "", "Bearer", "Bearer ", "Bearer nonsense", token().replace("Bearer", "Basic"),
                    token(key=other), token(key="x" * 32, alg="HS256"), token(key=None, alg="none"),
                    token(exp=time.time() - 120), token(exp=None), token(sub=None),
                    token(aud="anon"), token(iss="https://evil.test/auth/v1")):
            refused(bad)

        def offline(_):
            raise jwt.PyJWKClientConnectionError("offline")
        globals()["_keys"] = lambda _: SimpleNamespace(get_signing_key_from_jwt=offline)
        refused(token(), CannotCheck)
    finally:
        globals()["_keys"] = real
        os.environ.pop("SUPABASE_URL")
        if before is not None:
            os.environ["SUPABASE_URL"] = before
    print("auth self-check passed")


if __name__ == "__main__":
    _self_check()
