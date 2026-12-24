"""The private CA and the app's certificate for the preview's TLS link.

``up.py`` keeps them under ``<runtime>/app-link`` and runs this before any
container is changed. The gateway and the model enroller get the CA
certificate, the app its certificate and key; the CA's key is mounted nowhere.
Nothing here prints a key, a certificate or a tool's output.

- ``ca/ca.pem`` and ``ca-key/ca.key``: one CA, kept across starts.
- ``server/tls.crt`` and ``server/tls.key``: renewed before it expires.
"""

import importlib.util
import os
import re
import shutil
import ssl
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
# The app's Compose service name: what the gateway connects to and what the
# certificate must carry.
NAME = "app"
CA_DAYS = 3650
DAYS = 365
RENEW_WITHIN = 30
# OpenSSL's X509_V_FLAG_NO_CHECK_TIME, which Python does not name: the dates
# are judged on their own, so the handshake below proves signature and name.
NO_CHECK_TIME = 0x200000
CONFIG = """[req]
distinguished_name = name
prompt = no
[name]
CN = {cn}
[ca]
basicConstraints = critical,CA:TRUE,pathlen:0
keyUsage = critical,keyCertSign,cRLSign
nameConstraints = critical,permitted;DNS:{san}
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid:always
[server]
subjectAltName = DNS:{san}
basicConstraints = critical,CA:FALSE
keyUsage = critical,digitalSignature,keyEncipherment
extendedKeyUsage = serverAuth
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid,issuer
"""


class LinkProblem(RuntimeError):
    """Why the link cannot be used, and the step that repairs it."""


def _certificates():
    """The server's standard-library certificate reader."""
    path = REPO / "components/control-plane/common/certificates.py"
    spec = importlib.util.spec_from_file_location("keeplane_certificates", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def folder(runtime):
    return Path(runtime) / "app-link"


def make_folders(runtime):
    """Every folder a container mounts must exist before Docker sees it."""
    base = folder(runtime)
    Path(runtime).mkdir(mode=0o700, parents=True, exist_ok=True)
    for path, mode in (
        (base, 0o700),
        (base / "ca", 0o755),
        (base / "ca-key", 0o700),
        (base / "server", 0o700),
    ):
        path.mkdir(exist_ok=True)
        path.chmod(mode)


def _openssl(work, *arguments):
    try:
        result = subprocess.run(
            ["openssl", *arguments],
            cwd=work,
            capture_output=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        result = None
    if result is None or result.returncode:
        raise LinkProblem("openssl could not make the certificates for the link.")


def _place(source, target, mode):
    """Put ``source`` at ``target`` whole, or not at all."""
    partial = target.with_name(target.name + ".part")
    partial.unlink(missing_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(partial, flags, mode), "wb") as output:
        output.write(source.read_bytes())
    partial.chmod(mode)
    os.replace(partial, target)


def make_ca(runtime, days=CA_DAYS):
    base = folder(runtime)
    with tempfile.TemporaryDirectory(prefix="keeplane-app-ca-") as work:
        work = Path(work)
        config = CONFIG.format(cn="Keeplane preview app link CA", san=NAME)
        (work / "ca.cnf").write_text(config)
        _openssl(
            work, "req", "-x509", "-newkey", "rsa:3072", "-nodes", "-sha256",
            "-keyout", "ca.key", "-out", "ca.pem", "-days", str(days),
            "-config", "ca.cnf", "-extensions", "ca",
        )  # fmt: skip
        # The certificate last: a CA counts as made only once it is there.
        _place(work / "ca.key", base / "ca-key/ca.key", 0o600)
        _place(work / "ca.pem", base / "ca/ca.pem", 0o644)


def make_server(runtime, days=DAYS, name=NAME):
    """A new certificate and key, moved into place as one pair."""
    base = folder(runtime)
    if not (base / "ca-key/ca.key").is_file():
        raise LinkProblem(
            f"The CA's key is missing. Remove {base} and run up.py again: a new CA "
            "and certificate are made."
        )
    new, old = base / "server.new", base / "server.old"
    for path in (new, old):
        shutil.rmtree(path, ignore_errors=True)
    with tempfile.TemporaryDirectory(prefix="keeplane-app-link-") as work:
        work = Path(work)
        (work / "server.cnf").write_text(CONFIG.format(cn=name, san=name))
        _openssl(
            work, "req", "-new", "-newkey", "rsa:2048", "-nodes", "-sha256",
            "-keyout", "tls.key", "-out", "server.csr", "-config", "server.cnf",
        )  # fmt: skip
        try:
            _openssl(
                work, "x509", "-req", "-in", "server.csr",
                "-CA", str(base / "ca/ca.pem"), "-CAkey", str(base / "ca-key/ca.key"),
                "-set_serial", "0x" + os.urandom(16).hex(), "-out", "tls.crt",
                "-days", str(days), "-sha256",
                "-extfile", "server.cnf", "-extensions", "server",
            )  # fmt: skip
        except LinkProblem:
            raise LinkProblem(
                "openssl could not sign the app's certificate with the CA. Remove "
                f"{base} and run up.py again: a new CA and certificate are made."
            ) from None
        new.mkdir(mode=0o700)
        _place(work / "tls.crt", new / "tls.crt", 0o644)
        _place(work / "tls.key", new / "tls.key", 0o600)
    if (base / "server").exists():
        os.replace(base / "server", old)
    os.replace(new, base / "server")
    shutil.rmtree(old, ignore_errors=True)


def _one_certificate(path):
    """The gateway and the enroller read this file: one certificate, no key."""
    return re.fullmatch(
        rb"-----BEGIN CERTIFICATE-----\n[A-Za-z0-9+/=\n]+"
        rb"-----END CERTIFICATE-----\n?",
        path.read_bytes(),
    )


def _dates(path, now):
    certificates = _certificates()
    try:
        first = certificates.pem_certificates(path.read_bytes())[0]
        return certificates.status(
            certificates.describe(first), now, RENEW_WITHIN
        )
    except (OSError, IndexError, UnicodeDecodeError, ValueError):
        return None


def _handshake(certfile, keyfile, cafile):
    """A TLS handshake in memory, checked as the gateway's calls are."""
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(certfile, keyfile, password=lambda: "")
    client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    client.load_verify_locations(cafile)
    client.verify_flags |= ssl.VERIFY_X509_STRICT | ssl.VerifyFlags(NO_CHECK_TIME)
    pipes = [ssl.MemoryBIO() for _ in range(2)]
    sides = [
        client.wrap_bio(pipes[0], pipes[1], server_hostname=NAME),
        server.wrap_bio(pipes[1], pipes[0], server_side=True),
    ]
    waiting = list(sides)
    for _ in range(10):
        for side in list(waiting):
            try:
                side.do_handshake()
                waiting.remove(side)
            except ssl.SSLWantReadError:
                pass
        if not waiting:
            return
    raise ssl.SSLError("The handshake did not finish")


def check(runtime, *, now=None, accept_expired_ca=False):
    """Refuse a pair the gateway's calls could not use; return its status row."""
    base = folder(runtime)
    now = now or datetime.now(timezone.utc)
    new_ca = f"Remove {base} and run up.py again: a new CA and certificate are made."
    new_pair = (
        f"Remove {base / 'server'} and run up.py again: a new certificate is made "
        "under the same CA."
    )
    ca = _dates(base / "ca/ca.pem", now)
    if ca is None or not _one_certificate(base / "ca/ca.pem"):
        raise LinkProblem("The CA certificate cannot be read. " + new_ca)
    if ca["status"] == "not yet valid":
        raise LinkProblem("The CA certificate is not valid yet. Check the clock.")
    if ca["status"] == "expired" and not accept_expired_ca:
        raise LinkProblem(
            f"The CA certificate expired on {ca['expires']}. " + new_ca
            + " To go on with it for now, run up.py with --accept-expired-ca."
        )
    leaf = _dates(base / "server/tls.crt", now)
    if leaf is None:
        raise LinkProblem("The app's certificate cannot be read. " + new_pair)
    if leaf["status"] == "expired":
        raise LinkProblem(
            f"The app's certificate expired on {leaf['expires']}. " + new_pair
        )
    if leaf["status"] == "not yet valid":
        raise LinkProblem("The app's certificate is not valid yet. Check the clock.")
    try:
        _handshake(
            base / "server/tls.crt", base / "server/tls.key", base / "ca/ca.pem"
        )
    except ssl.SSLCertVerificationError as error:
        raise LinkProblem(
            "The app's certificate does not pass against the CA "
            f"({error.verify_message}). " + new_ca
        ) from None
    except (OSError, ssl.SSLError, ValueError):
        raise LinkProblem(
            "The app's certificate and key do not match. " + new_pair
        ) from None
    return leaf


def authority_warning(runtime, *, now=None):
    """A sentence about a CA near or past its end, or None."""
    now = now or datetime.now(timezone.utc)
    row = _dates(folder(runtime) / "ca/ca.pem", now)
    if row is None or row["status"] not in ("expires soon", "expired"):
        return None
    ends = "expires" if row["status"] == "expires soon" else "expired"
    return (
        f"The certificate authority of the gateway's link to Keeplane {ends} on "
        f"{row['expires']}. To replace it, remove {folder(runtime)} and run up.py "
        "again."
    )


def ensure(runtime, *, now=None, accept_expired_ca=False):
    """Make what is missing, check it, and renew a certificate close to its end.

    A pair that is there is checked as found: renewal never turns a refused
    pair into an accepted one.
    """
    make_folders(runtime)
    base = folder(runtime)
    pair = [base / "server/tls.crt", base / "server/tls.key"]
    have_pair = [path.is_file() for path in pair]
    if not (base / "ca/ca.pem").is_file():
        if any(have_pair):
            raise LinkProblem(
                f"The CA certificate is missing. Remove {base} and run up.py "
                "again: a new CA and certificate are made."
            )
        make_ca(runtime)
    if not any(have_pair):
        make_server(runtime)
    row = check(runtime, now=now, accept_expired_ca=accept_expired_ca)
    # Without the CA's key nothing can be renewed; the pair still works.
    if row["status"] == "expires soon" and (base / "ca-key/ca.key").is_file():
        make_server(runtime)
        row = check(runtime, now=now, accept_expired_ca=accept_expired_ca)
    return row
