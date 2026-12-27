"""Wait until Compose no longer lists a stopped service as running."""

import time


# Docker before 28.3.0 can list a stopped container as running for a moment,
# and `compose start` then skips it without an error.
def wait_until_stopped(running, service, limit=30):
    """Poll ``running()``, the running ids of ``service``, until it is empty."""
    deadline = time.monotonic() + limit
    while running().strip():
        if time.monotonic() >= deadline:
            raise RuntimeError(
                f"{service} is still listed as running after it was stopped"
            )
        time.sleep(0.1)
