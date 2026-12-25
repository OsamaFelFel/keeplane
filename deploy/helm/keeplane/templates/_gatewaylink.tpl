{{- /*
The TLS link from the managed gateway to the app (port 3443). Off unless set.

It is turned on in two upgrades, so that no gateway copy ever calls a port
that no app pod serves:

1. gatewayLink.certificateSecret and gatewayLink.ca: the app serves 3443 beside
   3000, behind its own ClusterIP Service, and the network policies allow it.
   The gateway copies still call port 3000.
2. gatewayLink.gatewayCalls: the copies call the new Service over TLS.

gatewayLink.closePlainPort, after both, makes port 3000 answer no gateway check
and takes TCP 3000 out of the network rules between the gateway pods and the app.

The certificate Secret is the installer's. Its key is mounted into the app only;
the upgrade check's Job reads its tls.crt and never its key. The CA certificate is
public and reaches the gateway, the enroller and the app as a ConfigMap. The
chart takes no CA key, and makes no certificate.
*/ -}}

{{- define "keeplane.link.on" -}}
{{- if (.Values.gatewayLink | default dict).certificateSecret }}true{{ end -}}
{{- end -}}

{{- define "keeplane.link.calls" -}}
{{- if (.Values.gatewayLink | default dict).gatewayCalls }}true{{ end -}}
{{- end -}}

{{- define "keeplane.link.closed" -}}
{{- $close := (.Values.gatewayLink | default dict).closePlainPort -}}
{{- if and (kindIs "bool" $close) $close }}true{{ end -}}
{{- end -}}

{{- define "keeplane.link.service" -}}
{{- printf "%s-app-tls" .Release.Name -}}
{{- end -}}

{{- /* The name the gateway asks for, which the certificate must carry. */ -}}
{{- define "keeplane.link.host" -}}
{{- printf "%s.%s.svc" (include "keeplane.link.service" .) .Release.Namespace -}}
{{- end -}}

{{- /* Only pods that serve 3443 carry it, and only they are behind the Service. */ -}}
{{- define "keeplane.link.podLabel" -}}
keeplane.io/app-tls: "serving"
{{- end -}}

{{- /* Refuse unsafe or incomplete settings. Included from checks/first/gateway-link.yaml. */ -}}
{{- define "keeplane.link.check" -}}
{{- $link := .Values.gatewayLink | default dict -}}
{{- if not (kindIs "map" $link) -}}
{{- fail "gatewayLink must be a mapping" -}}
{{- end -}}
{{- range $key, $_ := $link -}}
{{- if not (has $key (list "certificateSecret" "ca" "gatewayCalls" "closePlainPort")) -}}
{{- fail (printf "gatewayLink.%s is not a setting. The chart takes the Secret with the app's certificate and key (certificateSecret), the CA certificate (ca), gatewayCalls and closePlainPort; it never takes a CA's private key." $key) -}}
{{- end -}}
{{- end -}}
{{- $secret := $link.certificateSecret | default "" -}}
{{- $ca := $link.ca | default "" -}}
{{- if not (and (kindIs "string" $secret) (kindIs "string" $ca)) -}}
{{- fail "gatewayLink.certificateSecret and gatewayLink.ca must be text" -}}
{{- end -}}
{{- if and $ca (not (regexMatch `^\s*(-----BEGIN CERTIFICATE-----[A-Za-z0-9+/=\s]+-----END CERTIFICATE-----\s*)+$` $ca)) -}}
{{- fail "gatewayLink.ca must hold only PEM certificates: no private key and no other text. The CA's private key never goes into the cluster." -}}
{{- end -}}
{{- if not (or (kindIs "invalid" $link.gatewayCalls) (kindIs "bool" $link.gatewayCalls)) -}}
{{- fail "gatewayLink.gatewayCalls must be true or false" -}}
{{- end -}}
{{- if not (or (kindIs "invalid" $link.closePlainPort) (kindIs "bool" $link.closePlainPort)) -}}
{{- fail "gatewayLink.closePlainPort must be true or false" -}}
{{- end -}}
{{- if or (and $secret (not $ca)) (and $ca (not $secret)) -}}
{{- fail "gatewayLink needs certificateSecret and ca together" -}}
{{- end -}}
{{- if and $link.gatewayCalls (not $secret) -}}
{{- fail "gatewayLink.gatewayCalls needs gatewayLink.certificateSecret and ca. First upgrade with those two, wait until the app has rolled out, then set gatewayCalls." -}}
{{- end -}}
{{- if $secret -}}
{{- if ne .Values.gateway.mode "managed" -}}
{{- fail "gatewayLink applies only to the managed gateway: a customer-run gateway (gateway.mode=existing) calls the app on its plain port. Leave gatewayLink unset." -}}
{{- end -}}
{{- if not (include "keeplane.enroller.on" .) -}}
{{- fail "gatewayLink needs gateway.enroller.enabled: without the model enroller the gateway copies make no call to the app" -}}
{{- end -}}
{{- end -}}
{{- if and $link.closePlainPort (not $link.gatewayCalls) -}}
{{- fail "gatewayLink.closePlainPort needs gatewayLink.gatewayCalls. First move the gateway's calls to TLS with gatewayCalls, wait until every gateway copy has been replaced, then set closePlainPort." -}}
{{- end -}}
{{- if $link.gatewayCalls -}}
{{- include "keeplane.link.rolledOut" . -}}
{{- end -}}
{{- include "keeplane.link.closing" . -}}
{{- end -}}

{{- /*
The third upgrade check asks the running release, linked or not: a closed one is
not opened by a values file that leaves closePlainPort out. Closing for the first
time waits until every gateway copy has been replaced by one that calls over TLS.
A release already closed is not held back, so that a broken rollout can be
repaired. Without the cluster, and on install, the lookups are empty.
*/ -}}
{{- define "keeplane.link.closing" -}}
{{- $close := (.Values.gatewayLink | default dict).closePlainPort -}}
{{- $app := lookup "apps/v1" "Deployment" .Release.Namespace (printf "%s-app" .Release.Name) -}}
{{- if $app -}}
{{- $closed := false -}}
{{- range dig "spec" "template" "spec" "containers" (list) $app -}}
{{- if eq .name "app" -}}
{{- range .env | default list -}}
{{- if and (eq .name "KEEPLANE_APP_TLS_CLOSE_PLAIN") (eq (toString .value) "1") -}}{{- $closed = true -}}{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- if and $closed (kindIs "invalid" $close) -}}
{{- fail "gatewayLink.closePlainPort is not set, and port 3000 is closed to the gateway in the running release. Set closePlainPort: true to stay closed, or false to open port 3000 to the gateway again." -}}
{{- end -}}
{{- if and (include "keeplane.link.closed" .) (not $closed) -}}
{{- $copies := lookup "apps/v1" "StatefulSet" .Release.Namespace (printf "%s-gateway" .Release.Name) | default dict -}}
{{- $moved := false -}}
{{- range dig "spec" "template" "spec" "containers" (list) $copies -}}
{{- if eq .name "model-enroller" -}}
{{- range .env | default list -}}
{{- if and (eq .name "KEEPLANE_APP_TLS") (eq (toString .value) "1") -}}{{- $moved = true -}}{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- $want := int (dig "spec" "replicas" 1 $copies) -}}
{{- $status := $copies.status | default dict -}}
{{- $done := and (ge (int ($status.observedGeneration | default 0)) (int (dig "metadata" "generation" 0 $copies))) (eq (int ($status.replicas | default 0)) $want) (eq (int ($status.updatedReplicas | default 0)) $want) (eq (int ($status.readyReplicas | default 0)) $want) -}}
{{- if not (and $moved $done) -}}
{{- fail (printf "gatewayLink.closePlainPort: not every gateway copy has been replaced by one that calls over TLS and is ready. First upgrade with gatewayCalls only, wait for `kubectl -n %s rollout status statefulset/%s-gateway`, then set closePlainPort." .Release.Namespace .Release.Name) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{- /*
Refuses to move the gateway's calls until the running app Deployment serves the
listener and has rolled out. It asks the cluster, so it needs `get` on the
app Deployment and the gateway StatefulSet. Where the chart is rendered without
the cluster (helm template, --dry-run, a GitOps tool) both lookups are empty:
it cannot tell, renders, and NOTES and the guide say what to confirm. A release
whose copies already call over TLS is not held back, so that a broken rollout
can still be repaired.
*/ -}}
{{- define "keeplane.link.rolledOut" -}}
{{- $app := lookup "apps/v1" "Deployment" .Release.Namespace (printf "%s-app" .Release.Name) -}}
{{- if $app -}}
{{- $copies := lookup "apps/v1" "StatefulSet" .Release.Namespace (printf "%s-gateway" .Release.Name) -}}
{{- $moved := false -}}
{{- range dig "spec" "template" "spec" "containers" (list) ($copies | default dict) -}}
{{- if eq .name "model-enroller" -}}
{{- range .env | default list -}}
{{- if eq .name "KEEPLANE_APP_TLS" -}}{{- $moved = true -}}{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- if not $moved -}}
{{- $serves := eq (dig "spec" "template" "metadata" "labels" "keeplane.io/app-tls" "" $app) "serving" -}}
{{- $want := int (dig "spec" "replicas" 1 $app) -}}
{{- $status := $app.status | default dict -}}
{{- $done := and (ge (int ($status.observedGeneration | default 0)) (int (dig "metadata" "generation" 0 $app))) (eq (int ($status.replicas | default 0)) $want) (eq (int ($status.updatedReplicas | default 0)) $want) (eq (int ($status.availableReplicas | default 0)) $want) -}}
{{- if not (and $serves $done) -}}
{{- fail (printf "gatewayLink.gatewayCalls: the app does not serve the TLS port on every pod yet. First upgrade with gatewayLink.certificateSecret and ca only, wait for `kubectl -n %s rollout status deployment/%s-app`, then set gatewayCalls." .Release.Namespace .Release.Name) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{- define "keeplane.link.appEnv" -}}
- name: KEEPLANE_APP_TLS
  value: "1"
- name: KEEPLANE_APP_TLS_CERT_FILE
  value: /run/keeplane-app-tls/tls.crt
- name: KEEPLANE_APP_TLS_KEY_FILE
  value: /run/keeplane-app-tls/tls.key
{{ include "keeplane.link.caEnv" . }}
{{- end -}}

{{- /* The path the gateway reads the CA from; the enroller and the app use the same. */ -}}
{{- define "keeplane.link.caEnv" -}}
- name: KEEPLANE_APP_TLS_CA_FILE
  value: /run/keeplane-app-tls-ca/ca.crt
{{- end -}}

{{- /* No subPath, so a renewed certificate or CA arrives without a restart. */ -}}
{{- define "keeplane.link.caMount" -}}
- name: app-tls-ca
  mountPath: /run/keeplane-app-tls-ca
  readOnly: true
{{- end -}}

{{- define "keeplane.link.caVolume" -}}
- name: app-tls-ca
  configMap:
    name: {{ .Release.Name }}-app-tls-ca
{{- end -}}

{{- define "keeplane.link.certMount" -}}
- name: app-tls
  mountPath: /run/keeplane-app-tls
  readOnly: true
{{- end -}}

{{- /* Takes the keys to mount, so that only the app gets the private key. */ -}}
{{- define "keeplane.link.certVolume" -}}
- name: app-tls
  secret:
    secretName: {{ .root.Values.gatewayLink.certificateSecret | quote }}
    defaultMode: 0440
    items:
      {{- range .keys }}
      - key: {{ . }}
        path: {{ . }}
      {{- end }}
{{- end -}}
