"""Caching data tokens, the wrong way and the right way.

Exchanging a sign-in token for a data token takes a call to the
identity provider. A busy agent makes thousands of queries an hour, so
every real system caches data tokens. The cache key decides whose
token comes back, and getting it wrong hands one person's access to
the next person who asks.

Both caches have the same get_or_exchange() method, so you can swap
one for the other and watch the difference.
"""

import time

from identity import (
    AGENT_AUDIENCE,
    DATA_AUDIENCE,
    DATA_SCOPE,
    TokenError,
    exchange_on_behalf_of,
    verify,
)


# Listing 3.10: the broken token cache
class NaiveTokenCache:
    """THE BROKEN VERSION. Keyed on audience and scope only."""

    def __init__(self, exchange=exchange_on_behalf_of):
        self.exchange = exchange
        self.tokens = {}
        self.exchanges = 0

    def get_or_exchange(self, sign_in_token, audience=DATA_AUDIENCE,
                        scope=DATA_SCOPE):
        """Return a cached data token, or exchange for a new one."""
        # BUG: nothing in the key says WHO the token is for. The first
        # person to ask fills the cache, and everyone after them gets
        # that person's token, and that person's data.
        key = (audience, scope)
        if key not in self.tokens:
            self.tokens[key] = self.exchange(sign_in_token, audience,
                                             scope)
            self.exchanges += 1
        return self.tokens[key]


# Listing 3.11: the fixed token cache
class TokenCache:
    """Keyed on the person, audience and scope, and respects expiry."""

    def __init__(self, exchange=exchange_on_behalf_of, now=time.time,
                 margin_s=30):
        self.exchange = exchange
        self.now = now
        # Swap a token a little before it expires, so it can't run out
        # in the middle of a query.
        self.margin_s = margin_s
        self.tokens = {}
        self.exchanges = 0

    def get_or_exchange(self, sign_in_token, audience=DATA_AUDIENCE,
                        scope=DATA_SCOPE):
        """Return this person's cached data token, or a fresh one."""
        # The person comes from the VERIFIED sign-in token, never from
        # anything the caller passes alongside it.
        person = verify(sign_in_token, AGENT_AUDIENCE, self.now())
        key = (person["sub"], audience, scope)
        token = self.tokens.get(key)
        if token is not None:
            try:
                verify(token, audience, self.now() + self.margin_s)
                return token
            except TokenError:
                del self.tokens[key]       # expired, or about to
        token = self.exchange(sign_in_token, audience, scope,
                              now=self.now())
        self.tokens[key] = token
        self.exchanges += 1
        return token
