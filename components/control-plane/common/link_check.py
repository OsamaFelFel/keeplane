"""The check before an upgrade of the certificate and the CA of the app's TLS link.

It reads the app's certificate and the CA certificate the gateway is given,
never a key; a certificate and key that do not match are refused by the app
when it starts. Its sentences hold subject names and dates only.
"""

from datetime import datetime, timezone

from common.certificate_chain import verify
from common.certificates import (
    WARNING_DAYS,
    CertificateError,
    describe,
    pem_certificates,
    status,
)

GUIDE = "docs/guide/certificate-operations.md"
# Set by the chart on the check's Job only.
CERTIFICATE_FILE = "KEEPLANE_APP_TLS_CHECK_CERT_FILE"
AUTHORITY = "KEEPLANE_APP_TLS_CHECK_CA"
NAME = "KEEPLANE_APP_TLS_CHECK_NAME"
NEW_CERTIFICATE = (
    "Put a certificate for {name} that the CA signed, with its key, in the "
    "Secret gatewayLink.certificateSecret."
)
NEW_AUTHORITY = "Set gatewayLink.ca to the certificate of the CA that signed it."


class LinkRefused(ValueError):
    pass


def _rows(data, now):
    return [status(describe(der), now, WARNING_DAYS) for der in pem_certificates(data)]


def _subject(row):
    return row["subject"] or "(no subject name)"


def check(environ, now=None):
    """Sentences to warn with; LinkRefused with the fault and the repair."""
    now = now or datetime.now(timezone.utc)
    name = environ.get(NAME, "")
    repair = NEW_CERTIFICATE.format(name=name)
    try:
        with open(environ[CERTIFICATE_FILE], "rb") as source:
            served = source.read()
        certificate = _rows(served, now)[0]
    except (KeyError, OSError, IndexError, UnicodeDecodeError, ValueError):
        raise LinkRefused(
            "The app's certificate (tls.crt) cannot be read. " + repair
        ) from None
    authority = environ.get(AUTHORITY, "").encode()
    try:
        authorities = _rows(authority, now)
        if not authorities:
            raise CertificateError("no certificate")
    except (UnicodeDecodeError, ValueError):
        raise LinkRefused(
            "gatewayLink.ca holds no certificate that can be read. " + NEW_AUTHORITY
        ) from None
    subject = _subject(certificate)
    if certificate["status"] == "expired":
        raise LinkRefused(
            f"The app's certificate ({subject}) expired on {certificate['expires']}. "
            + repair
        )
    if certificate["status"] == "not yet valid":
        raise LinkRefused(
            f"The app's certificate ({subject}) is not valid yet. Check the clocks, "
            "or use a certificate that is valid now."
        )
    try:
        fault = verify(served, authority, name)
        strict_fault = not fault and verify(served, authority, name, strict=True)
    except (OSError, AttributeError, ValueError):
        raise LinkRefused(
            "The app's certificate could not be checked against gatewayLink.ca. "
            f"See {GUIDE}."
        ) from None
    if fault:
        wrong_name, sentence = fault
        if wrong_name:
            raise LinkRefused(
                f"The app's certificate ({subject}) lacks the name {name}. " + repair
            )
        raise LinkRefused(
            f"The app's certificate ({subject}) does not pass against gatewayLink.ca "
            f"({sentence}). " + NEW_AUTHORITY + " Or: " + repair
        )
    warnings = []
    if strict_fault:
        warnings.append(
            "The gateway accepts the app's certificate, but the admin view will show "
            "an error that says its checks are refused: the certificate or the CA "
            f"does not pass OpenSSL's strict check ({strict_fault[1]}). Make them as "
            f"{GUIDE} shows, under 'Kubernetes'."
        )
    for label, row in [("The app's certificate", certificate)] + [
        ("The CA certificate", row) for row in authorities
    ]:
        if row["status"] == "expired":
            # The gateway still accepts an expired CA, so this does not stop.
            warnings.append(f"{label} ({_subject(row)}) expired on {row['expires']}.")
        elif row["status"] in ("expires soon", "not yet valid"):
            warnings.append(
                f"{label} ({_subject(row)}): {row['status']}, expires on {row['expires']}."
            )
    return warnings
