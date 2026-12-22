"""The command of the customer-run gateway compatibility Job.

``python -m integrations.gateway.preflight``
"""

import sys

from .agentgateway.preflight import main

if __name__ == "__main__":
    sys.exit(main())
