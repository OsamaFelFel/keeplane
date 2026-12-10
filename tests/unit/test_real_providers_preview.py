"""Cases RPP-01 to RPP-07 in real-providers-preview-cases.md.

Nothing here starts containers. Compose renders the files with `config`, which
needs the Docker CLI but no daemon.
"""

import importlib.util
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("local_up", ROOT / "deploy/local/up.py")
up = importlib.util.module_from_spec(spec)
spec.loader.exec_module(up)

FIXTURE = "https://cloud-provider:18443/v1"
FIXTURE_CA = "/run/preview-ca/ca.pem"


def rendered(extra=""):
    """The merged preview configuration, as the launcher's .env feeds Compose."""
    with tempfile.TemporaryDirectory() as folder:
        env = Path(folder) / ".env"
        env.write_text(
            "GATEWAY_RUNTIME_KEY_HASH=sha256:a\nGATEWAY_ADMIN_KEY_HASH=sha256:b\n"
            + extra
        )
        result = subprocess.run(
            ["docker", "compose", "--env-file", str(env)]
            + ["-f", "compose.yaml", "-f", "deploy/local/runtime.yaml"]
            + ["--profile", "qwen", "--profile", "runtime", "config"]
            + ["--format", "json"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=True,
        )
    return json.loads(result.stdout)["services"]


class Requested(unittest.TestCase):
    def test_default_is_the_fixture(self):  # RPP-01
        self.assertFalse(up.real_providers_requested(False, {}))
        self.assertFalse(
            up.real_providers_requested(False, {"KEEPLANE_REAL_PROVIDERS": "0"})
        )

    def test_flag_or_variable_turns_it_on(self):  # RPP-02
        self.assertTrue(up.real_providers_requested(True, {}))
        self.assertTrue(
            up.real_providers_requested(False, {"KEEPLANE_REAL_PROVIDERS": "1"})
        )

    def test_flag_is_parsed(self):  # RPP-02
        text = (ROOT / "deploy/local/up.py").read_text()
        self.assertIn('"--real-providers"', text)

    def test_settings_hold_no_secret(self):  # RPP-03
        text = up.real_providers_env()
        self.assertEqual(
            text.splitlines(),
            [
                "KEEPLANE_PREVIEW_OPENAI_BASE_URL=",
                "KEEPLANE_PREVIEW_ANTHROPIC_BASE_URL=",
                f"KEEPLANE_PREVIEW_CA_FILE={up.SYSTEM_CA_FILE}",
            ],
        )
        self.assertNotIn("KEY", text.replace("KEEPLANE", ""))


@unittest.skipUnless(shutil.which("docker"), "needs the Docker CLI to render Compose")
class Rendered(unittest.TestCase):
    def test_default_keeps_the_fixture(self):  # RPP-04
        services = rendered()
        for name in ("app", "gateway"):
            self.assertEqual(services[name]["environment"]["SSL_CERT_FILE"], FIXTURE_CA)
        app = services["app"]["environment"]
        self.assertEqual(app["PREVIEW_OPENAI_BASE_URL"], FIXTURE)
        self.assertEqual(app["PREVIEW_ANTHROPIC_BASE_URL"], FIXTURE)

    def test_real_mode_empties_addresses_and_trusts_system_bundle(self):  # RPP-05
        services = rendered(up.real_providers_env())
        app = services["app"]["environment"]
        self.assertEqual(app["PREVIEW_OPENAI_BASE_URL"], "")
        self.assertEqual(app["PREVIEW_ANTHROPIC_BASE_URL"], "")
        for name in ("app", "gateway"):
            trust = services[name]["environment"]["SSL_CERT_FILE"]
            self.assertEqual(trust, up.SYSTEM_CA_FILE)
            self.assertNotEqual(trust, FIXTURE_CA)

    def test_real_mode_covers_the_guarded_gateway(self):  # RPP-06
        gateway = rendered(up.real_providers_env())["gateway"]
        self.assertEqual(gateway["command"][1], "/installed/gateway.json")
        self.assertEqual(gateway["environment"]["SSL_CERT_FILE"], up.SYSTEM_CA_FILE)

    def test_trust_is_never_empty(self):  # RPP-07
        for extra in ("", up.real_providers_env()):
            for name in ("app", "gateway"):
                self.assertTrue(rendered(extra)[name]["environment"]["SSL_CERT_FILE"])


if __name__ == "__main__":
    unittest.main()
