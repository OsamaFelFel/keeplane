# The gateway's calls to the app over TLS

Run: `python -m pytest tests/unit/test_gateway_app_tls.py`. The option is in
the gateway facade only; nothing in the product sets it.

| Case | Given | Expected |
| --- | --- | --- |
| ATL-01 | Generate the config without the option, in the Kubernetes and Docker preview shapes. | Byte for byte what was generated before the option existed; no TLS setting. |
| ATL-02 | Generate it with the option. | The entry check, each model's check and each personal-key exchange go to the app's TLS port with exactly the CA file and name; nothing else changes. The port is the one no model may use. |
| ATL-03 | Read back a gateway that serves exactly that. | Accepted. |
| ATL-04 | Read back one where a served check has another TLS setting, CA, name, host or port, or none. | Refused. |
| ATL-05 | Ask for TLS and read back a plain gateway, or the reverse. | Refused. |
| ATL-06 | Compile the expected form of each call. | Only the exact TLS form is accepted, shown with the TLS row first. |
| ATL-07 | The CA file is missing, empty, damaged, too large, holds anything but certificates (a key), or two joined on one line. | Refused. One or two whole certificates, with comments or CRLF, are accepted. |
| ATL-08 | Give settings that cannot be used; use the in-memory gateway. | Refused; the second implementation behaves the same way. |
