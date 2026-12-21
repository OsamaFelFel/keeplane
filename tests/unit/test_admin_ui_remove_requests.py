"""Every removal in the admin UI goes through the shared `sendRemoval` helper.

The server accepts a change only with a JSON content type and the action header, so
a raw DELETE written at a call site would be refused (case ARR-01).
"""

import re
from pathlib import Path

UI = Path(__file__).parents[2] / "components/admin-ui/src"


def test_arr_01_no_raw_delete_request_outside_the_shared_helper():
    found = [
        str(path.relative_to(UI))
        for path in sorted(UI.rglob("*.ts*"))
        if path.name != "api.ts" and re.search(r"""method:\s*['"]DELETE['"]""", path.read_text())
    ]
    assert found == []


def test_arr_02_the_helper_sends_json_the_action_header_and_a_body():
    helper = re.search(r"export function sendRemoval<.*?\n}\n", (UI / "app/api.ts").read_text(), re.S).group(0)
    for part in ("method: 'DELETE'", "'Content-Type': 'application/json'", "'X-Keeplane-Action': '1'", "body: '{}'"):
        assert part in helper
