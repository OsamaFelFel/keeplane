"""Repair only managed provider-key permissions before the app starts."""

from integrations.gateway.selection import configured_gateway


def prepare(directory, *, uid=65532, gid=65532):
    configured_gateway().repair_provider_key_permissions(directory, uid=uid, gid=gid)


if __name__ == "__main__":
    try:
        prepare("/provider-keys")
    except (OSError, ValueError):
        raise SystemExit("Provider-key permissions could not be prepared.") from None
    print("Provider-key storage is ready.")
