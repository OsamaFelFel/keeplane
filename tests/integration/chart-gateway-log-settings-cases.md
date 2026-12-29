# Chart gateway log setting cases

Run `.venv/bin/python -m pytest tests/integration/test_chart_gateway_log_settings.py`.
The cases render the chart with `helm template --namespace keeplane` and need
Helm 3.19 or newer, found through `KEEPLANE_HELM_BIN`, else `helm` on `PATH`.
Without Helm they are skipped, and a skipped case is not a pass. They read the
parsed `config.yaml` of the rendered gateway ConfigMap.

The settings are
[what the gateway logs and keeps](../../docs/guide/gateway-configuration.md#what-the-gateway-logs-and-keeps).

| Case | Steps | Expected |
| --- | --- | --- |
| GLS-01 | Render a managed install on the chart's defaults, in gateway mode `database` and `readonly`. | The gateway's file holds the access log's field list and the logging settings exactly as the trusted base carries them. |
| GLS-02 | Set another key under `accessLog`, `logging` or the file's `config`. | It is rendered beside the three. |
| GLS-03 | Set another field list, log level or `database.enabled`; set the three to the chart's own values. | Another value is rendered as given; the chart's own values give the same render as setting nothing. |
| GLS-04 | Set one of the three, or one of its parents, to `null` or to something that is no mapping. | The render is refused; the message names each absent setting's values path and default, and the guide section. |
| GLS-05 | Render a chart whose default values hold none of the three, as values kept from another chart do. | The render is refused and names all three. |
| GLS-06 | Turn the enroller on, with and without the defaults, and with another value. | The trusted base made from the render is the same either way; another value is refused when the base is made. |
| GLS-07 | Render a customer-run gateway with and without the defaults, also with `null` and other values. | The two renders are the same, byte for byte, and nothing is refused. |
