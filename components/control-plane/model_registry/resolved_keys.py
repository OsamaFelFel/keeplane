"""Read a private managed credential only for a trusted server consumer."""

from pathlib import Path

from common.errors import StorageUnavailable
from integrations.gateway.selection import configured_gateway

from common.outbound.provider_key_http import valid_personal_key


class ResolvedProviderKey:
    __slots__ = ("_value",)

    def __init__(self, value):
        self._value = value

    def __repr__(self):
        return "ResolvedProviderKey(<redacted>)"

    __str__ = __repr__

    def for_provider(self):
        """Plaintext for trusted transport only. Never serialize or log this value."""
        return self._value


def read_private_key(directory, name):
    try:
        directory = Path(directory)
        gateway = configured_gateway()
        if not directory.is_absolute() or not gateway.names_provider_key(name):
            raise ValueError
        raw = gateway.read_private_provider_key(directory, name)
        value = raw.decode("ascii")
        if not valid_personal_key(value):
            raise ValueError
        return ResolvedProviderKey(value)
    except (OSError, ValueError, TypeError, UnicodeError):
        raise StorageUnavailable("Provider key is unavailable") from None
