"""The command of the customer-run gateway compatibility Job.

``python -m integrations.gateway.preflight``
"""

import sys

from .selection import preflight_main

if __name__ == "__main__":
    sys.exit(preflight_main())
