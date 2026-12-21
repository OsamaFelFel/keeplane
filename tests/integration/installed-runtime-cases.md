# Authorize an explicitly installed model

Run `python -m pytest tests/integration/test_installed_runtime.py`.
These are HTTP/database checks of the private server gate, with a synthetic
management reader. They do not install a native listener or prove serving state.

```mermaid
flowchart LR
  G[Gateway metadata and private callback identity] --> C[Current developer credential]
  C --> M[Fresh operator manifest]
  M --> D[Complete raw definition and revision]
  D --> W[Declared file and effective configuration]
  W --> A[Applied routing and guards]
  A --> P[Current project access and model class policy]
  P --> R[Canonical actor, project and model only]
```

Both `POST /internal/runtime/installed/entry` and
`POST /internal/runtime/installed/selected` require the current Bearer credential
and private gateway callback key. Entry accepts only `project_id` and `model_id`.
Selected also requires a constant `definition_fingerprint` from its installed
native policy. The returned metadata contains no key, filename or fingerprint.

| Case | Expected result |
| --- | --- |
| Both stages match current enrollment, identity and project policy | Return canonical metadata; leave raw native resources unchanged. |
| Manifest is absent, disabled, malformed, oversized, writable by others or a symbolic link | Deny before gateway reads. |
| Approved model is absent from the exact installed list | Deny, including outside models, file models and virtual/wildcard aliases. |
| Resource, revision, approval, key choice or either complete configuration changes | Deny. |
| Valid request health/failure measurements change after a provider error and recovery | Both stages keep the same enrollment; the manifest is unchanged. |
| Eviction, endpoint membership, capacity, destination, guard or auth changes | Deny even alongside valid measurement changes. |
| Operator enrolls a newer revision but the selected overlay still carries the old fingerprint | Entry may succeed; the old selected overlay denies. |
| Shared key disappears, changes content/name or becomes a symbolic link | Deny; do not return the key. |
| Shared key file can no longer be read (mode 0 as a non-root user, or a forced read denial) | Deny; do not return the key. |
| Project class changes or the developer signs out | Apply the new policy on the next request. |
| Client adds prompt, authority fields or a forged fingerprint header | Refuse unexpected metadata; ignore the header. |
| The manifest uses the old applied signature | Deny until the operator explicitly reenrolls. |
| The stored applied digest is that of the earlier gateway version (1.6.0), and the gateway now serves the 1.8.1 shape | Deny every check with "Gateway authorization is unavailable" until the models are enrolled again (`test_digest_stored_for_the_earlier_gateway_denies_until_enrolled_again`). |

The mode-0 case needs a non-root user, because root reads a file whatever its
mode; under root it is reported as skipped with a reason that names root. The
forced case runs for every user: the file-open call refuses that one key file
with the same permission error, so the same refusal is proven either way.

This bounded gate does not accept personal provider keys or publish configuration.
The actual managed installation must prove applied guards before enabling its
operator declaration. No compare-and-swap or in-flight revocation is claimed.
