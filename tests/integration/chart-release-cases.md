# Chart images and pull secrets

These cases render the Helm chart for an install from a private registry
(task 014-16). They are in `test_chart_release_images.py` and are skipped where
Helm is missing. Rendering proves what the chart asks Kubernetes to create.

| Case | Given | Expected result |
| --- | --- | --- |
| REL-01 Every image is one value | PostgreSQL mode with the enroller, CLI sign-in and an extra CA bundle, `app.image` and `agentgateway-standalone.image` set to a private registry by digest | Every `image:` line the chart renders is one of those two references. |
| REL-02 The pull secret reaches every pod | The same values with `app.imagePullSecrets`, and a managed install with nothing else turned on | The app Deployment, the gateway StatefulSet and each hook Job name the pull secret, with or without the enroller or the extra CAs. |
| REL-03 The bundled gateway Deployment runs no pod | The same values | The gateway chart's own Deployment stays at zero copies, so it needs no pull secret; the chart runs the copies itself. |
