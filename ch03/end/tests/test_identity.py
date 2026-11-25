"""Sign-in tokens, their checks, and the on-behalf-of exchange."""

import pytest
from identity import (
    AGENT_AUDIENCE,
    DATA_AUDIENCE,
    DATA_TOKEN_SECONDS,
    SIGN_IN_SECONDS,
    MissingSigningKey,
    TokenError,
    encode,
    exchange_on_behalf_of,
    read_claims,
    sign_in,
    verify,
)

NOW = 1_786_000_000      # a fixed clock, so the tests never drift


def test_sign_in_and_verify(kora_db):
    """Amara's token says who she is and what she may see."""
    token = sign_in("amara", kora_db, now=NOW)
    claims = verify(token, AGENT_AUDIENCE, now=NOW)
    assert claims["sub"] == "amara"
    assert claims["role"] == "regional_manager"
    assert claims["regions"] == ["North"]
    assert claims["exp"] == NOW + SIGN_IN_SECONDS


def test_finance_sees_every_region(kora_db):
    """Grace's scope is ALL, written out as the real region names."""
    claims = read_claims(sign_in("grace", kora_db, now=NOW))
    assert claims["regions"] == ["North", "South", "East", "West",
                                 "Online"]


def test_token_is_readable_json(kora_db):
    """Anyone can read a token. Only the key holder can make one."""
    token = sign_in("tomas", kora_db, now=NOW)
    assert token.count(".") == 2
    assert read_claims(token)["name"] == "Tomas"


def test_tampered_token_fails(kora_db):
    """Swap Tomas's regions for North and the signature breaks."""
    head, _, sig = sign_in("tomas", kora_db, now=NOW).split(".")
    claims = read_claims(sign_in("tomas", kora_db, now=NOW))
    claims["regions"] = ["North"]
    forged_body = encode(claims).split(".")[1]
    with pytest.raises(TokenError, match="bad signature"):
        verify(f"{head}.{forged_body}.{sig}", AGENT_AUDIENCE, now=NOW)


def test_token_from_another_key_fails(kora_db, monkeypatch):
    """A token signed with a different key is not ours."""
    token = sign_in("amara", kora_db, now=NOW)
    monkeypatch.setenv("KORA_SIGNING_KEY", "some-other-key")
    with pytest.raises(TokenError, match="bad signature"):
        verify(token, AGENT_AUDIENCE, now=NOW)


def test_expired_token_fails(kora_db):
    token = sign_in("amara", kora_db, now=NOW)
    later = NOW + SIGN_IN_SECONDS + 1
    with pytest.raises(TokenError, match="expired"):
        verify(token, AGENT_AUDIENCE, now=later)


def test_wrong_audience_fails(kora_db):
    """A sign-in token can't be used as a data token."""
    token = sign_in("amara", kora_db, now=NOW)
    with pytest.raises(TokenError, match="wrong audience"):
        verify(token, DATA_AUDIENCE, now=NOW)


def test_not_a_token_fails():
    with pytest.raises(TokenError, match="not a token"):
        verify("hello", AGENT_AUDIENCE, now=NOW)


def test_exchange_keeps_the_person_and_narrows_the_token(kora_db):
    """Same sub and regions, new audience, shorter life."""
    sign_in_token = sign_in("tomas", kora_db, now=NOW)
    data_token = exchange_on_behalf_of(sign_in_token, now=NOW)
    before = read_claims(sign_in_token)
    after = verify(data_token, DATA_AUDIENCE, now=NOW)
    assert after["sub"] == before["sub"] == "tomas"
    assert after["regions"] == before["regions"] == ["West"]
    assert after["aud"] == DATA_AUDIENCE != before["aud"]
    assert after["scope"] == "data.read"
    assert after["exp"] == NOW + DATA_TOKEN_SECONDS
    assert after["exp"] < before["exp"]


def test_exchange_refuses_an_expired_sign_in(kora_db):
    sign_in_token = sign_in("tomas", kora_db, now=NOW)
    with pytest.raises(TokenError, match="expired"):
        exchange_on_behalf_of(sign_in_token,
                              now=NOW + SIGN_IN_SECONDS + 1)


def test_exchange_refuses_a_data_token(kora_db):
    """You can't exchange a data token for another data token."""
    data_token = exchange_on_behalf_of(
        sign_in("tomas", kora_db, now=NOW), now=NOW)
    with pytest.raises(TokenError, match="wrong audience"):
        exchange_on_behalf_of(data_token, now=NOW)


def test_unknown_person_cannot_sign_in(kora_db):
    with pytest.raises(TokenError, match="No Kora app user"):
        sign_in("mallory", kora_db, now=NOW)


def test_missing_key_is_explained(kora_db, monkeypatch):
    monkeypatch.delenv("KORA_SIGNING_KEY")
    with pytest.raises(MissingSigningKey, match="KORA_SIGNING_KEY"):
        sign_in("amara", kora_db, now=NOW)
