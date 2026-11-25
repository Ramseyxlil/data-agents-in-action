"""The token cache bug from section 3.6, and its fix."""

from identity import DATA_AUDIENCE, read_claims, sign_in, verify
from token_cache import NaiveTokenCache, TokenCache


def test_naive_cache_hands_amaras_token_to_tomas(kora_db):
    """This test passes because the bug is real. Keep it that way."""
    cache = NaiveTokenCache()
    amaras = cache.get_or_exchange(sign_in("amara", kora_db))
    tomass = cache.get_or_exchange(sign_in("tomas", kora_db))
    assert tomass == amaras
    assert read_claims(tomass)["sub"] == "amara"
    assert read_claims(tomass)["regions"] == ["North"]
    assert cache.exchanges == 1


def test_fixed_cache_keeps_people_apart(kora_db):
    cache = TokenCache()
    amaras = cache.get_or_exchange(sign_in("amara", kora_db))
    tomass = cache.get_or_exchange(sign_in("tomas", kora_db))
    assert verify(amaras, DATA_AUDIENCE)["sub"] == "amara"
    assert verify(tomass, DATA_AUDIENCE)["sub"] == "tomas"
    assert verify(tomass, DATA_AUDIENCE)["regions"] == ["West"]


def test_fixed_cache_reuses_a_persons_token(kora_db):
    """Caching still works: the same person doesn't re-exchange."""
    cache = TokenCache()
    first = cache.get_or_exchange(sign_in("amara", kora_db))
    again = cache.get_or_exchange(sign_in("amara", kora_db))
    assert again == first
    assert cache.exchanges == 1


def test_expiry_forces_a_new_exchange(kora_db):
    """Once the data token has run out, the cache gets a fresh one."""
    clock = [1_786_000_000]
    cache = TokenCache(now=lambda: clock[0])
    sign_in_token = sign_in("amara", kora_db, now=clock[0])
    first = cache.get_or_exchange(sign_in_token)
    clock[0] += 11 * 60          # past the ten minute data token
    second = cache.get_or_exchange(sign_in_token)
    assert second != first
    assert cache.exchanges == 2
    assert verify(second, DATA_AUDIENCE, now=clock[0])["sub"] == "amara"
