{{- /*
The private model enroller (ADR 027) in each managed gateway copy Pod, with
Keeplane's protected runtime on that copy, and the app's per-copy guard-status
check. Both are off by default; the check can be on only with the enroller.

With the enroller, each copy runs Keeplane's protected runtime, as the Docker
preview does (deploy/local/prepare_runtime.py and runtime.yaml): the init
container writes a disabled declaration, the callback key, and the trusted
base, which is this chart's rendered gateway configuration with its key-hash
variables written out; the gateway container starts from that base
(-f /installed/gateway.json) instead of the ConfigMap; and the enroller's first
pass enrols the saved models on the fresh copy, reading its guard back before
it enables the declaration. The base is part of the Pod template, so any change
to the gateway configuration restarts the copies one at a time and each starts
afresh from the new base.

The enroller is a second container in every gateway copy Pod of the
StatefulSet, so it shares that copy's network namespace and reads its
loopback-only applied state, as in the Docker preview. It opens no port, runs
as the app user with a read-only root file system, gets no Kubernetes API
token (the Pod already has none) and has resource limits.

The gateway Pod has no fsGroup with PostgreSQL (it shares the provider-key
volume), so Secret files mounted there could be read only by root. The
enroller's credentials therefore reach only its init container, as
secretKeyRef environment values, and prepare_enroller_files.py writes the ones
this copy needs into an in-memory folder that only the enroller mounts, read
only: the approvals role's password, this copy's own status role and password
(picked by Pod name, so no enroller holds another copy's status password), the
two gateway keys, the database CA and a random signing secret of its own. The
gateway container gets none of them.

The guard is a Pod-local folder (keeplane-guard, at /installed) that only the
enroller mounts read-write; the gateway container mounts it read-only and the
app never mounts it. It holds the protected runtime: the declaration, the
guarded gateway configuration, the trusted base and the callback key. The
callback key (key callback-key of gateway.keysSecret) is the one credential
the gateway reads from it: its protected checks send it to the app, which
reads the same key from its mounted gateway keys.
*/ -}}

{{- define "keeplane.enroller.on" -}}
{{- $enroller := .Values.gateway.enroller | default dict -}}
{{- if $enroller.enabled }}true{{ end -}}
{{- end -}}

{{- /* KEEPLANE_GUARD_STATUS_CHECK: on with the enroller, or when asked. */ -}}
{{- define "keeplane.guardStatusCheck.on" -}}
{{- if or .Values.app.guardStatusCheck (include "keeplane.enroller.on" .) }}true{{ end -}}
{{- end -}}

{{- /* Refuse unsafe or incomplete enroller and guard-status settings. Included from checks/first/model-enroller.yaml. */ -}}
{{- define "keeplane.enroller.check" -}}
{{- $enroller := .Values.gateway.enroller | default dict -}}
{{- $managed := eq .Values.gateway.mode "managed" -}}
{{- if $enroller.enabled -}}
{{- if not $managed -}}
{{- fail "gateway.enroller.enabled applies only to the managed gateway. Keeplane writes no guard on a customer-run gateway (gateway.mode=existing): its checks read the saved approvals on every request, so model changes apply without an enroller. Leave gateway.enroller.enabled false." -}}
{{- end -}}
{{- if not .Values.app.postgres.enabled -}}
{{- fail "gateway.enroller needs app.postgres: each copy's enroller records what it confirmed in the guard-status table, which only PostgreSQL keeps. The local trial's SQLite file stays with the app." -}}
{{- end -}}
{{- /* The protected runtime starts each copy from this chart's gateway
configuration; see keeplane.enroller.runtimeBase. */ -}}
{{- $gateway := index .Values "agentgateway-standalone" -}}
{{- if ne (toString $gateway.mode) "database" -}}
{{- fail "gateway.enroller needs agentgateway-standalone.mode=database: every gateway copy must read the same saved models from the gateway database, which the enroller enrols on each copy" -}}
{{- end -}}
{{- $startup := dig "config" "config" (dict) $gateway -}}
{{- if not (kindIs "map" $startup) -}}
{{- fail "agentgateway-standalone.config.config must be a mapping" -}}
{{- end -}}
{{- $admin := index $startup "adminAddr" -}}
{{- if and (not (kindIs "invalid" $admin)) (ne (toString $admin) "127.0.0.1:15000") -}}
{{- fail (printf "gateway.enroller keeps the gateway's admin address on loopback (127.0.0.1:15000), where only the enroller in the same Pod reads it; agentgateway-standalone.config.config.adminAddr is %v. Leave it unset." $admin) -}}
{{- end -}}
{{- /* The trusted base carries the gateway database address, and the base
reaches the init container's settings in the StatefulSet and the guard files.
Its password must therefore stay a ${...} variable the gateway reads from its
own environment (from a Secret, as every credential is). A URL with no
password is allowed; any other userinfo, and a password or sslpassword query
parameter that is not a single variable, is refused. The message never
repeats the URL.

Connection libraries differ in which "@" ends the userinfo: an authority
parser (libpq, WHATWG URL) stops looking at the first "/" (or "?" or "#"),
while others (tokio-postgres) take the first "@" anywhere in the URL, so
postgresql://u:1234/x?y@h/db is host u and port 1234 to one and password
1234/x?y to another. The chart therefore holds the text before the first "@"
to the rule under every reading: when the URL has an "@" at all, the text
before the first one must be a user name with no ":", "/", "?" or "#", and at
most a single ${...} password. A URL with an "@" but no user name, such as
host:5432/db?application_name=team@site, is refused, since the first-"@"
reading takes 5432/db?application_name=team as a password; the "@" can be
written %40 there.

After that first "@", a second "@" is allowed only in a query value, such as
?application_name=team@site, and only when the part before the first "/" is a
well-formed authority: the user name and optional ${...} password, "@", a
host name or bracketed IPv6 address and an optional numeric port. The
database path may hold no "@". Any other URL may hold only the one "@".

libpq and tokio-postgres have no fragment: a "#" after the host is ordinary
text, part of the database name or of a query value. So nothing after a "#"
is set aside: an "@" after "#" in the path counts as in the path, and every
"&" parameter after the first "?" is checked, including one after a "#"
(?x=1#&password=secret). A query parameter name with "%" is refused, as
libraries decode it (pass%77ord is password). */ -}}
{{- $url := toString (dig "database" "postgres" "url" "" $gateway) -}}
{{- $address := regexReplaceAll `(?i)^postgres(ql)?://` $url "" -}}
{{- $variable := `\$\{[A-Za-z_][A-Za-z0-9_]*\}` -}}
{{- $authority := regexReplaceAll `(?s)/.*$` $address "" -}}
{{- $wellFormed := and (contains "/" $address) (regexMatch (printf `^[A-Za-z0-9._~%%+-]*(:%s)?@([A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(:[0-9]+)?$` $variable) $authority) -}}
{{- $literal := false -}}
{{- if contains "@" $address -}}
{{- $userinfo := printf `^[^:@/?#]*(:%s)?@` $variable -}}
{{- if not (regexMatch $userinfo $address) -}}
{{- $literal = true -}}
{{- else if $wellFormed -}}
{{- $path := regexReplaceAll `(?s)\?.*$` (trimPrefix $authority $address) "" -}}
{{- $literal = contains "@" $path -}}
{{- else -}}
{{- $literal = not (regexMatch (printf `%s[^@]*$` $userinfo) $address) -}}
{{- end -}}
{{- end -}}
{{- $query := join "?" (rest (splitList "?" $address)) -}}
{{- range splitList "&" $query -}}
{{- if and (regexMatch `(?i)^(ssl)?password=` .) (not (regexMatch (printf `(?i)^(ssl)?password=%s$` $variable) .)) -}}
{{- $literal = true -}}
{{- end -}}
{{- if contains "%" (regexReplaceAll `(?s)=.*$` . "") -}}
{{- $literal = true -}}
{{- end -}}
{{- end -}}
{{- if $literal -}}
{{- fail "gateway.enroller needs the gateway database password in agentgateway-standalone.database.postgres.url as a variable the gateway reads from its own environment, not written literally: the URL reaches each copy's init step settings and guard files. Write it as the guides show, postgresql://keeplane:${KEEPLANE_DB_PASSWORD}@<host>:5432/keeplane, with KEEPLANE_DB_PASSWORD from a Secret in agentgateway-standalone.extraEnv (see docs/guide/gateway-database-secret.md)." -}}
{{- end -}}
{{- $role := "^[a-z_][a-z0-9_]{0,62}$" -}}
{{- $copies := int .Values.gateway.copies -}}
{{- $approvals := toString ($enroller.approvalsUser | default "") -}}
{{- if not (regexMatch $role $approvals) -}}
{{- fail "gateway.enroller.approvalsUser must name the enroller's read-only approvals role in lowercase letters, digits and underscores (see docs/guide/guard-status-roles.md)" -}}
{{- end -}}
{{- $roles := $enroller.statusRoles | default list -}}
{{- if not (kindIs "slice" $roles) -}}
{{- fail "gateway.enroller.statusRoles must be a list with one status role per gateway copy" -}}
{{- end -}}
{{- if ne (len $roles) $copies -}}
{{- fail (printf "gateway.enroller.statusRoles must list exactly one status role per gateway copy, in copy order: gateway.copies is %d, but %d roles are listed" $copies (len $roles)) -}}
{{- end -}}
{{- range $index, $name := $roles -}}
{{- if not (and (kindIs "string" $name) (regexMatch $role $name)) -}}
{{- fail (printf "gateway.enroller.statusRoles[%d] must be a role name in lowercase letters, digits and underscores" $index) -}}
{{- end -}}
{{- end -}}
{{- $appUser := toString .Values.app.postgres.user -}}
{{- $migrationUser := toString .Values.app.postgres.migration.user -}}
{{- if not (regexMatch $role $appUser) -}}
{{- fail "gateway.enroller needs app.postgres.user in lowercase letters, digits and underscores: the guard-status grants name the app role" -}}
{{- end -}}
{{- $all := concat (list $appUser $migrationUser $approvals) $roles -}}
{{- if ne (len (uniq $all)) (len $all) -}}
{{- fail "gateway.enroller needs its own roles: the approvals role and every copy's status role must differ from each other, from app.postgres.user and from app.postgres.migration.user" -}}
{{- end -}}
{{- if not $enroller.approvalsSecret -}}
{{- fail "gateway.enroller.approvalsSecret is required: an installer-made Secret with key password for gateway.enroller.approvalsUser" -}}
{{- end -}}
{{- if not $enroller.statusSecret -}}
{{- fail "gateway.enroller.statusSecret is required: an installer-made Secret with keys copy-0-password, copy-1-password and so on, one per gateway copy's status role" -}}
{{- end -}}
{{- $shared := list .Values.app.postgres.credentialsSecret .Values.app.postgres.migration.credentialsSecret .Values.app.postgres.identitySecret .Values.gateway.keysSecret -}}
{{- if or (has $enroller.approvalsSecret $shared) (has $enroller.statusSecret $shared) -}}
{{- fail "gateway.enroller.approvalsSecret and statusSecret must be Secrets of their own, not the app's, the migration's, the identity or the gateway keys Secret" -}}
{{- end -}}
{{- $last := printf "%s-gateway-%d" .Release.Name (sub $copies 1) -}}
{{- if gt (len $last) 63 -}}
{{- fail (printf "gateway.enroller names each copy by its Pod name, which must be at most 63 characters; %s is longer. Use a shorter release name." $last) -}}
{{- end -}}
{{- $limits := dig "resources" "limits" (dict) $enroller -}}
{{- if not (and (kindIs "map" $limits) $limits.cpu $limits.memory) -}}
{{- fail "gateway.enroller.resources.limits needs cpu and memory: the enroller runs beside every gateway copy and must not take its resources" -}}
{{- end -}}
{{- /* The enroller's own volumes; installer volumes may not reuse their names. */ -}}
{{- $reserved := list "keeplane-guard" "keeplane-enroller-files" "keeplane-enroller-provider-keys" -}}
{{- if include "keeplane.link.calls" . }}{{- $reserved = append $reserved "app-tls-ca" -}}{{- end -}}
{{- range .Values.gateway.extraVolumes -}}
{{- if and (kindIs "map" .) (has (toString .name) $reserved) -}}
{{- fail (printf "gateway.extraVolumes uses the name %s, which the model enroller needs; rename that volume" .name) -}}
{{- end -}}
{{- end -}}
{{- range .Values.gateway.extraVolumeMounts -}}
{{- $path := trimSuffix "/" (toString (.mountPath | default "")) -}}
{{- if and (kindIs "map" .) (or (eq $path "/installed") (hasPrefix "/installed/" $path)) -}}
{{- fail "gateway.extraVolumeMounts mounts something at or under /installed, where the gateway reads the enroller's guard; choose another path" -}}
{{- end -}}
{{- end -}}
{{- /* The guard folder belongs to user 65532 with mode 0700, as in the
Docker preview, so the gateway reads it only as that user. */ -}}
{{- $gw := index .Values "agentgateway-standalone" -}}
{{- range $where, $context := dict "securityContext" ($gw.securityContext | default dict) "podSecurityContext" ($gw.podSecurityContext | default dict) -}}
{{- $user := index $context "runAsUser" -}}
{{- if and (not (kindIs "invalid" $user)) (ne (int $user) 65532) -}}
{{- fail (printf "gateway.enroller needs the gateway to run as user 65532, which owns the guard folder (mode 0700); agentgateway-standalone.%s.runAsUser is %v. Leave it unset or set it to 65532." $where $user) -}}
{{- end -}}
{{- end -}}
{{- /* The trusted base reaches the init container as one environment value,
and Linux refuses to start a process with a single value over 128 KiB
(MAX_ARG_STRLEN), name included. The chart keeps a margin; the init step
(prepare_enroller_files.MAX_BASE) has the same limit. */ -}}
{{- $baseLimit := 122880 -}}
{{- $baseSize := len (include "keeplane.enroller.runtimeBase" .) -}}
{{- if gt $baseSize $baseLimit -}}
{{- fail (printf "gateway.enroller passes the gateway configuration to each copy's init step as one environment value, KEEPLANE_ENROLLER_RUNTIME_BASE, and Linux will not start a container with a value over 128 KiB. The rendered configuration is %d bytes, over the chart's limit of %d bytes (120 KiB). Shorten agentgateway-standalone.config, for example by listing fewer models there." $baseSize $baseLimit) -}}
{{- end -}}
{{- /* Developers reach the protected port 5000 through the public entry
(gateway-runtime-service.yaml); the gateway ingress policy admits it there
only from networkPolicy.publicEntry. */ -}}
{{- $np := .Values.networkPolicy -}}
{{- $entry := $np.publicEntry | default dict -}}
{{- if and $np.gatewayIngressEnabled (not (or $entry.namespaceSelector $entry.podSelector)) -}}
{{- fail "gateway.enroller with networkPolicy.gatewayIngressEnabled needs networkPolicy.publicEntry.namespaceSelector or podSelector: the labels of your ingress controller's namespace or pods. The gateway ingress policy admits only them to the protected model port 5000; without them developers could not reach protected models." -}}
{{- end -}}
{{- end -}}
{{- if .Values.app.guardStatusCheck -}}
{{- if not $managed -}}
{{- fail "app.guardStatusCheck applies only to the managed gateway: a customer-run gateway (gateway.mode=existing) has no enroller and no guard-status rows, so leave it false" -}}
{{- end -}}
{{- if not $enroller.enabled -}}
{{- fail "app.guardStatusCheck can be on only together with the model enroller: turning on gateway.enroller turns it on. On its own no gateway copy would confirm a model, so every protected check would be refused. Leave it false." -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{- define "keeplane.enroller.securityContext" -}}
runAsNonRoot: true
runAsUser: 65532
runAsGroup: 65532
privileged: false
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop: [ALL]
seccompProfile:
  type: RuntimeDefault
{{- end -}}

{{- /*
The protected runtime's trusted base, as JSON: the gateway configuration the
bundled chart renders into its ConfigMap (the same values, the database
storage and address it adds), with the admin address pinned to loopback as in
the Docker preview's runtime-base.json. Its ${...} variables stay as they are;
the init container writes out only the key hashes. Nothing secret is in it.
*/ -}}
{{- define "keeplane.enroller.runtimeBase" -}}
{{- $bundled := index .Subcharts "agentgateway-standalone" -}}
{{- $base := include "agentgateway-standalone.renderedConfig" $bundled | fromYaml -}}
{{- $startup := get $base "config" | default dict -}}
{{- $_ := set $startup "adminAddr" "127.0.0.1:15000" -}}
{{- /* Read by the gateway only at start, so it is here and not written at
enrolment (integrations/gateway/runtime_config.SENSITIVE_HEADERS). Headers
listed in the gateway values are kept. */ -}}
{{- $sensitive := concat (get $startup "sensitiveHeaders" | default list) (list "authorization" "x-api-key" "x-keeplane-gateway-credential") | uniq | sortAlpha -}}
{{- $_ := set $startup "sensitiveHeaders" $sensitive -}}
{{- $_ := set $base "config" $startup -}}
{{- toJson $base -}}
{{- end -}}

{{- /* Writes this copy's credentials and protected runtime, then exits. */ -}}
{{- define "keeplane.enroller.initContainer" -}}
{{- $enroller := .Values.gateway.enroller -}}
- name: prepare-model-enroller
  image: {{ .Values.app.image | quote }}
  imagePullPolicy: {{ .Values.app.pullPolicy }}
  command: [python, "-I", /app/prepare_enroller_files.py]
  env:
    - name: KEEPLANE_GATEWAY_COPY
      valueFrom:
        fieldRef:
          fieldPath: metadata.name
    - name: KEEPLANE_ENROLLER_COPY_PREFIX
      value: {{ printf "%s-gateway-" .Release.Name | quote }}
    - name: KEEPLANE_ENROLLER_STATUS_ROLES
      value: {{ join "," $enroller.statusRoles | quote }}
    - name: KEEPLANE_ENROLLER_APPROVALS_PASSWORD
      valueFrom:
        secretKeyRef:
          name: {{ $enroller.approvalsSecret | quote }}
          key: password
    {{- range $index := until (int .Values.gateway.copies) }}
    - name: KEEPLANE_ENROLLER_STATUS_PASSWORD_{{ $index }}
      valueFrom:
        secretKeyRef:
          name: {{ $enroller.statusSecret | quote }}
          key: {{ printf "copy-%d-password" $index }}
    {{- end }}
    - name: KEEPLANE_ENROLLER_DATABASE_CA
      valueFrom:
        secretKeyRef:
          name: {{ required "app.postgres.caSecret is required" .Values.app.postgres.caSecret | quote }}
          key: ca.crt
    - name: KEEPLANE_ENROLLER_GATEWAY_ADMIN_KEY
      valueFrom:
        secretKeyRef:
          name: {{ .Values.gateway.keysSecret | quote }}
          key: admin-key
    - name: KEEPLANE_ENROLLER_GATEWAY_RUNTIME_KEY
      valueFrom:
        secretKeyRef:
          name: {{ .Values.gateway.keysSecret | quote }}
          key: runtime-key
    {{- /* The protected runtime (see keeplane.enroller.runtimeBase). */}}
    - name: KEEPLANE_ENROLLER_CALLBACK_KEY
      valueFrom:
        secretKeyRef:
          name: {{ .Values.gateway.keysSecret | quote }}
          key: callback-key
    {{- /* The key hashes the gateway reads, from the same Secret keys its
    extraEnv entries name (checks/first/managed-gateway-keys.yaml); the next
    hashes only while a key rotation adds them. */}}
    {{- $wired := list }}
    {{- range (index .Values "agentgateway-standalone").extraEnv | default list }}
    {{- if kindIs "map" . }}
    {{- $wired = append $wired (toString .name) }}
    {{- end }}
    {{- end }}
    {{- range $name, $key := dict "GATEWAY_ADMIN_KEY_HASH" "admin-key-hash" "GATEWAY_RUNTIME_KEY_HASH" "runtime-key-hash" "GATEWAY_ADMIN_KEY_HASH_NEXT" "admin-key-hash-next" "GATEWAY_RUNTIME_KEY_HASH_NEXT" "runtime-key-hash-next" }}
    {{- if has $name $wired }}
    - name: KEEPLANE_ENROLLER_{{ $name }}
      valueFrom:
        secretKeyRef:
          name: {{ $.Values.gateway.keysSecret | quote }}
          key: {{ $key }}
    {{- end }}
    {{- end }}
    - name: KEEPLANE_ENROLLER_RUNTIME_BASE
      value: {{ include "keeplane.enroller.runtimeBase" . | quote }}
    {{- /* The listed http model addresses the gateway's admin limit allows. */}}
    - name: PREVIEW_RUNNER_URLS
      value: {{ .Values.app.runnerUrls | quote }}
  volumeMounts:
    - name: keeplane-enroller-files
      mountPath: /run/keeplane-enroller
    - name: keeplane-guard
      mountPath: /guard
  securityContext:
    {{- include "keeplane.enroller.securityContext" . | nindent 4 }}
  resources:
    {{- toYaml $enroller.resources | nindent 4 }}
{{- end -}}

{{- define "keeplane.enroller.container" -}}
{{- $enroller := .Values.gateway.enroller -}}
{{- $files := "/run/keeplane-enroller/files" -}}
- name: model-enroller
  image: {{ .Values.app.image | quote }}
  imagePullPolicy: {{ .Values.app.pullPolicy }}
  command:
    - python
    - /app/manage.py
    - run_model_enroller
    - --callback-host
    {{- if include "keeplane.link.calls" . }}
    - {{ printf "%s:3443" (include "keeplane.link.host" .) | quote }}
    {{- else }}
    - {{ printf "%s-app:3000" .Release.Name | quote }}
    {{- end }}
  env:
    - name: GATEWAY_URL
      value: http://127.0.0.1:4000
    - name: GATEWAY_MODE
      value: managed
    - name: GATEWAY_ADMIN_KEY_FILE
      value: {{ $files }}/gateway-admin-key
    - name: GATEWAY_RUNTIME_KEY_FILE
      value: {{ $files }}/gateway-runtime-key
    - name: RUNTIME_AUTHORIZER_KEY_FILE
      value: /installed/callback-key
    - name: RUNTIME_GUARD_MANIFEST_FILE
      value: /installed/manifest.json
    - name: GATEWAY_FILE_CONFIG
      value: /installed/gateway.json
    - name: PROVIDER_KEY_DIR
      value: /provider-keys
    {{- /* The enroller enrols only a base built from these same values. */}}
    - name: PREVIEW_RUNNER_URLS
      value: {{ .Values.app.runnerUrls | quote }}
    - name: PUBLIC_ORIGIN
      value: {{ include "keeplane.postgres.publicOrigin" . | quote }}
    - name: KEEPLANE_DATABASE_HOST
      value: {{ .Values.app.postgres.host | quote }}
    - name: KEEPLANE_DATABASE_PORT
      value: {{ .Values.app.postgres.port | quote }}
    - name: KEEPLANE_DATABASE_NAME
      value: {{ .Values.app.postgres.database | quote }}
    - name: KEEPLANE_DATABASE_SSLMODE
      value: verify-full
    - name: KEEPLANE_DATABASE_SSLROOTCERT_FILE
      value: {{ $files }}/database-ca.crt
    - name: KEEPLANE_DATABASE_USER
      value: {{ $enroller.approvalsUser | quote }}
    - name: KEEPLANE_DATABASE_PASSWORD_FILE
      value: {{ $files }}/approvals-password
    - name: KEEPLANE_DATABASE_READ_ONLY
      value: "1"
    - name: KEEPLANE_GATEWAY_COPY
      valueFrom:
        fieldRef:
          fieldPath: metadata.name
    - name: KEEPLANE_GUARD_STATUS_DATABASE_USER_FILE
      value: {{ $files }}/status-user
    - name: KEEPLANE_GUARD_STATUS_DATABASE_PASSWORD_FILE
      value: {{ $files }}/status-password
    - name: DJANGO_SECRET_KEY_FILE
      value: {{ $files }}/signing-secret
    - name: PYTHONDONTWRITEBYTECODE
      value: "1"
    {{- if include "keeplane.link.calls" . }}
    - name: KEEPLANE_APP_TLS
      value: "1"
    {{- include "keeplane.link.caEnv" . | nindent 4 }}
    {{- end }}
  volumeMounts:
    - name: keeplane-guard
      mountPath: /installed
      subPath: installed
    - name: keeplane-enroller-files
      mountPath: /run/keeplane-enroller
      readOnly: true
    - name: keeplane-enroller-provider-keys
      mountPath: /provider-keys
      readOnly: true
    {{- if include "keeplane.link.calls" . }}
    {{- include "keeplane.link.caMount" . | nindent 4 }}
    {{- end }}
  securityContext:
    {{- include "keeplane.enroller.securityContext" . | nindent 4 }}
  resources:
    {{- toYaml $enroller.resources | nindent 4 }}
{{- end -}}

{{- /* The gateway container reads the guard and nothing else of the enroller's. */ -}}
{{- define "keeplane.enroller.gatewayMount" -}}
- name: keeplane-guard
  mountPath: /installed
  subPath: installed
  readOnly: true
{{- end -}}

{{- define "keeplane.enroller.volumes" -}}
- name: keeplane-guard
  emptyDir:
    sizeLimit: 16Mi
- name: keeplane-enroller-files
  emptyDir:
    medium: Memory
    sizeLimit: 1Mi
- name: keeplane-enroller-provider-keys
  persistentVolumeClaim:
    claimName: {{ required "app.postgres.providerKeysClaim is required" .Values.app.postgres.providerKeysClaim | quote }}
    readOnly: true
{{- end -}}

{{- /* The migration Job's grants for the guard-status table, run after migrate. */ -}}
{{- define "keeplane.enroller.configureCommand" -}}
{{- $enroller := .Values.gateway.enroller -}}
{{- $parts := list "python /app/manage.py configure_guard_status_access" (printf "--app-role %s" .Values.app.postgres.user) (printf "--enroller-role %s" $enroller.approvalsUser) -}}
{{- range $index, $role := $enroller.statusRoles -}}
{{- $parts = append $parts (printf "--copy %s-gateway-%d=%s" $.Release.Name $index $role) -}}
{{- end -}}
{{- join " " $parts -}}
{{- end -}}
