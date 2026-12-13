"""A test-only extension: a suite source and a result handler.

Tests put this folder on sys.path (and PYTHONPATH, for the child process); its
`.dist-info` folder registers `suites` and `keep`. Other functions here are
registered by tests in their own `.dist-info` folders. The suite folders come
from SAMPLE_BENCHMARK_SUITES (os.pathsep separated) and `keep` writes the report
it is given to SAMPLE_BENCHMARK_RESULTS.
"""

import json
import os
import time


def suites():
    return [p for p in os.environ.get("SAMPLE_BENCHMARK_SUITES", "").split(os.pathsep) if p]


def keep(report):
    with open(os.environ["SAMPLE_BENCHMARK_RESULTS"], "w") as stream:
        json.dump(report, stream)


def raises(*arguments):
    raise RuntimeError("secret detail")


def sleeps(*arguments):
    time.sleep(30)


def not_a_list():
    return 5
