"""The check before an upgrade of the app's certificate and the gateway's CA.

Cases LC-01 to LC-07 in link-check-cases.md. The certificates are made with
openssl in a temporary folder.
"""

import contextlib
import os
import shutil
import socket
import ssl
import stat
import subprocess
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from common import certificate_chain, certificates, link_check

pytestmark = pytest.mark.skipif(
    not shutil.which("openssl"), reason="openssl makes the test certificates")
NAME = "keeplane-app-tls.keeplane.svc"
ROOT = Path(__file__).resolve().parents[2]


def openssl(*arguments):
    subprocess.run(["openssl", *map(str, arguments)], check=True, capture_output=True)


def authority(folder, stem, days=30):
    openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj", f"/CN={stem}",
            "-keyout", folder / f"{stem}.key", "-out", folder / f"{stem}.pem",
            "-days", days, "-addext", "basicConstraints=critical,CA:TRUE",
            "-addext", "keyUsage=critical,keyCertSign,cRLSign")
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


def guide_certificates(folder, commands):
    """Run the guide's openssl commands, as written, in an empty folder.

    The CA's key gets a passphrase, which each openssl reads from its input
    when it has no terminal.
    """
    folder.mkdir()
    answers = "openssl() { printf 'fixture\\nfixture\\n' | command openssl \"$@\"; }\n"
    subprocess.run(["bash", "-euc", answers + commands], cwd=folder, check=True,
                   capture_output=True, start_new_session=True, timeout=120)
    return folder / "ca.crt", folder / "tls.crt", folder / "tls.key"


def presented(certificate, key, ca):
    """What the admin view's check makes of a server with this certificate."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate, key)
    server = socket.create_server(("127.0.0.1", 0))

    def serve():
        with contextlib.suppress(OSError):
            while True:
                connection = server.accept()[0]
                with contextlib.suppress(OSError):
                    with context.wrap_socket(connection, server_side=True) as tls:
                        tls.recv(100)
                        tls.sendall(b"HTTP/1.1 404 Not Found\r\n\r\n")

    threading.Thread(target=serve, daemon=True).start()
    with server:
        return certificates.listener_presents(
            server.getsockname()[1], NAME, ca.read_text(), 10)[0]


def test_lc_07_the_guides_certificates_pass_both_checks(tmp_path):
    guide = (ROOT / "docs/guide/certificate-operations.md").read_text()
    block = guide.split("### Kubernetes", 1)[1].split("```console\n", 1)[1]
    commands = block.split("kubectl ", 1)[0]
    ca, certificate, key = guide_certificates(tmp_path / "as-written", commands)
    served, authority_text = certificate.read_bytes(), ca.read_bytes()
    for strict in (False, True):
        assert certificate_chain.verify(served, authority_text, NAME, strict) is None
    assert link_check.check(environ(certificate, ca)) == []
    assert presented(certificate, key, ca) is None

    # A CA without keyUsage: the gateway accepts it, the admin view does not.
    usage = '-addext "keyUsage=critical,keyCertSign,cRLSign" '
    assert commands.count(usage) == 1
    ca, certificate, key = guide_certificates(
        tmp_path / "no-usage", commands.replace(usage, ""))
    (warning,) = link_check.check(environ(certificate, ca))
    assert "admin view will show an error" in warning
    assert presented(certificate, key, ca) == "other_authority"

