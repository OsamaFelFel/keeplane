"""Whether a CA signed a certificate for a name, without the certificate's key.

For the check before an upgrade, which is given the app's certificate and the
gateway's CA but never the key. The standard library verifies a chain only in a
handshake, which needs the key, so this asks the OpenSSL library that Python
already uses. Dates are not judged here.
"""

import ctypes
import ctypes.util

from common.certificates import CertificateError, pem_certificates

# X509_V_FLAG_X509_STRICT, X509_V_FLAG_NO_CHECK_TIME and X509_CHECK_FLAG_NEVER_CHECK_SUBJECT.
STRICT = 0x20
NO_CHECK_TIME = 0x200000
NEVER_CHECK_SUBJECT = 0x20
# X509_V_ERR_HOSTNAME_MISMATCH.
WRONG_NAME = 62

_POINTER = ctypes.c_void_p
_FUNCTIONS = {
    "BIO_new_mem_buf": (_POINTER, [ctypes.c_char_p, ctypes.c_int]),
    "BIO_free": (ctypes.c_int, [_POINTER]),
    "d2i_X509_bio": (_POINTER, [_POINTER, _POINTER]),
    "X509_free": (None, [_POINTER]),
    "X509_STORE_new": (_POINTER, []),
    "X509_STORE_free": (None, [_POINTER]),
    "X509_STORE_add_cert": (ctypes.c_int, [_POINTER, _POINTER]),
    "OPENSSL_sk_new_null": (_POINTER, []),
    "OPENSSL_sk_push": (ctypes.c_int, [_POINTER, _POINTER]),
    "OPENSSL_sk_free": (None, [_POINTER]),
    "X509_STORE_CTX_new": (_POINTER, []),
    "X509_STORE_CTX_free": (None, [_POINTER]),
    "X509_STORE_CTX_init": (ctypes.c_int, [_POINTER] * 4),
    "X509_STORE_CTX_set_default": (ctypes.c_int, [_POINTER, ctypes.c_char_p]),
    "X509_STORE_CTX_get0_param": (_POINTER, [_POINTER]),
    "X509_VERIFY_PARAM_set1_host": (
        ctypes.c_int, [_POINTER, ctypes.c_char_p, ctypes.c_size_t]),
    "X509_VERIFY_PARAM_set_hostflags": (None, [_POINTER, ctypes.c_uint]),
    "X509_VERIFY_PARAM_set_flags": (ctypes.c_int, [_POINTER, ctypes.c_ulong]),
    "X509_verify_cert": (ctypes.c_int, [_POINTER]),
    "X509_STORE_CTX_get_error": (ctypes.c_int, [_POINTER]),
    "X509_verify_cert_error_string": (ctypes.c_char_p, [ctypes.c_long]),
}


def library():
    """OpenSSL's libcrypto with the functions used here declared."""
    try:
        loaded = ctypes.CDLL("libcrypto.so.3")
    except OSError:
        loaded = ctypes.CDLL(ctypes.util.find_library("crypto") or "libcrypto.so.3")
    for name, (result, arguments) in _FUNCTIONS.items():
        function = getattr(loaded, name)
        function.restype, function.argtypes = result, arguments
    return loaded


def _load(crypto, der):
    source = crypto.BIO_new_mem_buf(der, len(der))
    try:
        certificate = crypto.d2i_X509_bio(source, None)
    finally:
        crypto.BIO_free(source)
    if not certificate:
        raise CertificateError("a certificate cannot be read")
    return certificate


def verify(served, authority, name, strict=False):
    """None when the CA's certificates vouch for the served chain under ``name``.

    ``served`` and ``authority`` are PEM bytes; the first certificate of
    ``served`` is the server's, the rest its intermediates. Otherwise returns
    (whether the name is what fails, OpenSSL's sentence for the fault).
    ``strict`` adds OpenSSL's strict form checks, which the gateway does not
    make and the admin view does.
    """
    chain = pem_certificates(served)
    anchors = pem_certificates(authority)
    if not chain or not anchors:
        raise CertificateError("there is no certificate")
    crypto = library()
    held, store, others, context = [], None, None, None
    try:
        store = crypto.X509_STORE_new()
        for der in anchors:
            held.append(_load(crypto, der))
            crypto.X509_STORE_add_cert(store, held[-1])
        others = crypto.OPENSSL_sk_new_null()
        leaf = None
        for der in chain:
            held.append(_load(crypto, der))
            if leaf is None:
                leaf = held[-1]
            else:
                crypto.OPENSSL_sk_push(others, held[-1])
        context = crypto.X509_STORE_CTX_new()
        if crypto.X509_STORE_CTX_init(context, store, leaf, others) != 1:
            raise CertificateError("the certificates cannot be checked")
        crypto.X509_STORE_CTX_set_default(context, b"ssl_server")
        param = crypto.X509_STORE_CTX_get0_param(context)
        encoded = name.encode("idna")
        crypto.X509_VERIFY_PARAM_set_hostflags(param, NEVER_CHECK_SUBJECT)
        crypto.X509_VERIFY_PARAM_set1_host(param, encoded, len(encoded))
        crypto.X509_VERIFY_PARAM_set_flags(
            param, NO_CHECK_TIME | (STRICT if strict else 0))
        if crypto.X509_verify_cert(context) == 1:
            return None
        code = crypto.X509_STORE_CTX_get_error(context)
        sentence = crypto.X509_verify_cert_error_string(code).decode("ascii", "replace")
        return code == WRONG_NAME, sentence
    finally:
        if context:
            crypto.X509_STORE_CTX_free(context)
        if others:
            crypto.OPENSSL_sk_free(others)
        if store:
            crypto.X509_STORE_free(store)
        for certificate in held:
            crypto.X509_free(certificate)
