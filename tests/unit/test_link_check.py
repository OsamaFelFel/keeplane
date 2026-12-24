"""The check before an upgrade of the app's certificate and the gateway's CA.

Cases LC-01 to LC-06 in link-check-cases.md. The certificates are made with
openssl in a temporary folder.
"""

import os
import shutil
import stat
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from common import link_check

pytestmark = pytest.mark.skipif(
    not shutil.which("openssl"), reason="openssl makes the test certificates")
NAME = "keeplane-app-tls.keeplane.svc"


def openssl(*arguments):
    subprocess.run(["openssl", *map(str, arguments)], check=True, capture_output=True)


def authority(folder, stem, days=30):
    openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj", f"/CN={stem}",
            "-keyout", folder / f"{stem}.key", "-out", folder / f"{stem}.pem",
            "-days", days, "-addext", "basicConstraints=critical,CA:TRUE")
    return folder / f"{stem}.pem"


def leaf(folder, ca, name=NAME, days=20):
    extensions = folder / "leaf.cnf"
    extensions.write_text(
        f"subjectAltName=DNS:{name}\nbasicConstraints=critical,CA:FALSE\n"
        "extendedKeyUsage=serverAuth\n")
    openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=app",
            "-keyout", folder / "tls.key", "-out", folder / "tls.csr")
    openssl("x509", "-req", "-in", folder / "tls.csr", "-CA", ca, "-CAkey",
            ca.with_suffix(".key"), "-CAcreateserial", "-out", folder / "tls.crt",
            "-days", days, "-extfile", extensions)
    return folder / "tls.crt"


def environ(certificate, *authorities):
    return {
        link_check.CERTIFICATE_FILE: str(certificate),
        link_check.AUTHORITY: "".join(path.read_text() for path in authorities),
        link_check.NAME: NAME,
    }


def later(days):
    return datetime.now(timezone.utc) + timedelta(days=days)


def refusal(values, now=None):
    with pytest.raises(link_check.LinkRefused) as found:
        link_check.check(values, now)
    said = str(found.value)
    assert "BEGIN" not in said
    return said


@pytest.fixture
def made(tmp_path):
    ca = authority(tmp_path, "keeplane-test-ca", days=400)
    return tmp_path, ca, leaf(tmp_path, ca, days=200)


def test_lc_01_a_certificate_the_ca_signed_passes_without_its_key(made):
    folder, ca, certificate = made
    (folder / "tls.key").unlink()
    other = authority(folder, "unrelated", days=400)
    assert link_check.check(environ(certificate, ca)) == []
    assert link_check.check(environ(certificate, other, ca)) == []


def test_lc_02_another_ca_is_refused_with_the_repair(made):
    folder, _, certificate = made
    other = authority(folder, "keeplane-test-ca-2")
    said = refusal(environ(certificate, other))
    assert "does not pass against gatewayLink.ca" in said
    assert "Set gatewayLink.ca" in said
    # The same subject name as the signer is not enough.
    (folder / "twin").mkdir()
    twin = authority(folder / "twin", "keeplane-test-ca")
    assert "does not pass" in refusal(environ(certificate, twin))


def test_lc_03_a_certificate_without_the_name_is_refused(tmp_path):
    ca = authority(tmp_path, "ca")
    said = refusal(environ(leaf(tmp_path, ca, name="app"), ca))
    assert f"lacks the name {NAME}" in said and "certificateSecret" in said


def test_lc_04_dates_of_the_certificate_refuse_and_of_the_ca_warn(tmp_path):
    ca = authority(tmp_path, "ca", days=10)
    certificate = leaf(tmp_path, ca, days=300)
    assert [line.startswith("The CA certificate (ca): expires soon")
            for line in link_check.check(environ(certificate, ca))] == [True]
    # The gateway accepts an expired CA.
    assert "expired on" in link_check.check(environ(certificate, ca), later(20))[0]
    assert "app) expired on" in refusal(environ(certificate, ca), later(301))
    assert "not valid yet" in refusal(environ(certificate, ca), later(-2))


def test_lc_05_files_that_cannot_be_read_are_refused(made):
    folder, ca, certificate = made
    assert "tls.crt" in refusal(environ(folder / "missing", ca))
    (folder / "text").write_text("not a certificate")
    assert "gatewayLink.ca holds no certificate" in refusal(
        environ(certificate, folder / "text"))


def test_lc_06_the_kind_trial_keeps_the_cas_key_to_itself(tmp_path):
    from deploy.local import kind_protected

    given = {}
    installer = kind_protected.Installer("kubeconfig", tmp_path, "helm")
    installer.secret = lambda name, values, kind="Opaque": given.update(values)
    (tmp_path / "kind-protected").mkdir()
    previous = os.umask(0)
    try:
        folder = installer.link_secret()
        key = (folder / "ca.key").read_bytes()
        installer.link_secret()
    finally:
        os.umask(previous)
    assert sorted(given) == ["tls.crt", "tls.key"]
    assert (folder / "ca.key").read_bytes() == key  # one CA, kept
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert {stat.S_IMODE(path.stat().st_mode) for path in folder.iterdir()} == {0o600}
