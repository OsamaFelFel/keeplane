#!/bin/sh
# Start the disposable Kubernetes integration trial. Every Kubernetes command
# uses this project's isolated kubeconfig, never the workstation default.
#
# KEEPLANE_KUBECONFIG: kubeconfig file (default kind-kubeconfig in the
#   private credential folder below).
# KEEPLANE_RUNTIME_DIR: private credential folder (default
#   /private/tmp/keeplane-accounts-trial on macOS, .keeplane/local elsewhere,
#   the folder the Docker preview and the tests use there).
# KEEPLANE_KIND_QWEN=off: skip the optional Qwen runner and its model file.
# KEEPLANE_KIND_LOAD_IMAGES=off: load only the app image into kind; the node
#   pulls the digest-pinned public images itself. Some Docker image stores
#   save a digest-pinned image that kind's containerd cannot run.
# KEEPLANE_KIND_PROTECTED=on: also install the protected developer release
#   (PostgreSQL, CLI sign-in, the model enroller) at https://keeplane.kind.test
#   with deploy/local/kind_protected.py. Needs that name in /etc/hosts and the
#   cluster from deploy/local/kind-protected.yaml, which adds port 443.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
if [ -d /private/tmp ]; then
  EARLIER_KUBECONFIG=/private/tmp/keeplane-kind-kubeconfig
  DEFAULT_RUNTIME_DIR=/private/tmp/keeplane-accounts-trial
else
  EARLIER_KUBECONFIG=/tmp/keeplane-kind-kubeconfig
  DEFAULT_RUNTIME_DIR="$ROOT/.keeplane/local"
fi
QWEN=${KEEPLANE_KIND_QWEN:-on}
LOAD_PUBLIC_IMAGES=${KEEPLANE_KIND_LOAD_IMAGES:-on}
PROTECTED=${KEEPLANE_KIND_PROTECTED:-off}
HELM_BIN=${KEEPLANE_HELM_BIN:-helm}
PYTHON_IMAGE=python@sha256:2d9aefe2fef018a7eb2c13064c89c71929800fd2e5dccdbf52ea5da5bb8d929a
POSTGRES_IMAGE=postgres@sha256:721873c34ceb9f8d8fc265984940dc982404c105f19ad51be9fdc5970a6080ea
GATEWAY_IMAGE=cr.agentgateway.dev/agentgateway@sha256:d6298255637ec9712b02287d7eb097dc419dd2093b0946567714b51838b9b695
QWEN_MODEL=models/qwen2.5-coder-0.5b-instruct-q4_k_m.gguf
QWEN_SHA256=1d9614638d18024d0fbb36575a15f1302a3adf044df10345688ec4f6e1c4ff32
RUNTIME_DIR=${KEEPLANE_RUNTIME_DIR:-$DEFAULT_RUNTIME_DIR}
KUBECONFIG_PATH=${KEEPLANE_KUBECONFIG:-$RUNTIME_DIR/kind-kubeconfig}
FIRST_ADMIN_PASSWORD="$RUNTIME_DIR/first-admin-password"

cd "$ROOT"
for kind_tool in python3 node npm docker kind kubectl "$HELM_BIN" shasum openssl; do
  if ! command -v "$kind_tool" >/dev/null 2>&1; then
    printf 'Missing tool: %s. See docs/guide/kubernetes-local.md for prerequisites.\n' "$kind_tool" >&2
    exit 1
  fi
done
python3 - <<'PY'
import re
import subprocess
import sys

if sys.version_info < (3, 9):
    sys.exit("Python 3.9 or newer is required.")

def checked(command, message):
    try:
        result = subprocess.run(command, check=False, capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        sys.exit(message)
    if result.returncode:
        sys.exit(message)
    return result.stdout.strip()

version = checked(["node", "--version"], "Node.js could not be checked. Check its installation.")
match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", version)
if not match or tuple(int(part) for part in match.groups()[:2]) < (22, 12):
    sys.exit("Node.js 22.12 or newer is required. Update Node.js and retry.")
checked(["docker", "info", "--format", "{{.ServerVersion}}"],
        "Docker is unavailable. Start Docker, check access and retry.")
PY
if [ "$QWEN" != on ] && [ "$QWEN" != off ]; then
  printf 'KEEPLANE_KIND_QWEN must be on or off.\n' >&2
  exit 1
fi
if [ "$LOAD_PUBLIC_IMAGES" != on ] && [ "$LOAD_PUBLIC_IMAGES" != off ]; then
  printf 'KEEPLANE_KIND_LOAD_IMAGES must be on or off.\n' >&2
  exit 1
fi
if [ "$PROTECTED" != on ] && [ "$PROTECTED" != off ]; then
  printf 'KEEPLANE_KIND_PROTECTED must be on or off.\n' >&2
  exit 1
fi
if [ "$PROTECTED" = on ]; then
  python3 -B deploy/local/kind_protected.py check
fi
if [ "$QWEN" = on ]; then
  if [ ! -f "$QWEN_MODEL" ]; then
    printf 'Missing %s; download it using docs/guide/local-preview.md first.\n' "$QWEN_MODEL" >&2
    exit 1
  fi
  ACTUAL_QWEN_SHA256=$(shasum -a 256 "$QWEN_MODEL" | cut -d ' ' -f 1)
  if [ "$ACTUAL_QWEN_SHA256" != "$QWEN_SHA256" ]; then
    printf 'Qwen model checksum does not match the pinned file.\n' >&2
    exit 1
  fi
fi
python3 deploy/local/runtime_folder.py "$RUNTIME_DIR"
python3 - "$KUBECONFIG_PATH" <<'PY'
import os
import stat
import sys

path = sys.argv[1]
if os.path.lexists(path):
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        sys.exit(f"The kubeconfig {path} must be a file of your own that no one else can open (mode 0600), not a link. Remove it or name another.")
PY
if [ -z "${KEEPLANE_KUBECONFIG:-}" ] && [ -e "$EARLIER_KUBECONFIG" ]; then
  printf 'The kubeconfig an earlier run left at %s is not used. This run writes %s. Delete the old file.\n' \
    "$EARLIER_KUBECONFIG" "$KUBECONFIG_PATH" >&2
fi
if [ ! -f "$FIRST_ADMIN_PASSWORD" ]; then
  python3 -c 'import os,pathlib,secrets,sys; os.umask(0o077); p=pathlib.Path(sys.argv[1]); p.write_text(secrets.token_urlsafe(32)+"\n"); p.chmod(0o600)' "$FIRST_ADMIN_PASSWORD"
fi
python3 - "$RUNTIME_DIR" <<'PY'
import hashlib
import os
from pathlib import Path
import secrets
import sys

os.umask(0o077)  # every file below is private from the moment it exists
root = Path(sys.argv[1])
for kind in ("runtime", "admin"):
    path = root / f"gateway-{kind}-key"
    if not path.exists():
        path.write_text(secrets.token_urlsafe(32) + "\n")
        path.chmod(0o600)
    digest = hashlib.sha256(path.read_text().strip().encode()).hexdigest()
    hash_path = root / f"gateway-{kind}-key-hash"
    hash_path.write_text("sha256:" + digest + "\n")
    hash_path.chmod(0o600)
cloud_key = root / "cloud-provider-key"
if not cloud_key.exists():
    cloud_key.write_text(secrets.token_urlsafe(32) + "\n")
    cloud_key.chmod(0o600)
for name in ("gateway-db-password", "supplied-gateway-db-password"):
    path = root / name
    if not path.exists():
        # URL-safe characters work for both PostgreSQL and the gateway URI.
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
            stream.write(secrets.token_urlsafe(32))
PY
if [ ! -d components/admin-ui/node_modules ]; then
  (cd components/admin-ui && npm ci)
fi
(cd components/admin-ui && npm run build)
if [ "$LOAD_PUBLIC_IMAGES" = on ]; then
  docker pull "$PYTHON_IMAGE"
  docker pull "$POSTGRES_IMAGE"
  docker pull "$GATEWAY_IMAGE"
fi
docker build -f components/control-plane/Dockerfile -t keeplane-preview:kind-local .

KIND_CONFIG=deploy/local/kind.yaml
if [ "$PROTECTED" = on ]; then
  KIND_CONFIG=deploy/local/kind-protected.yaml
fi
if kind get clusters | grep -qx keeplane; then
  (umask 077 && kind export kubeconfig --name keeplane --kubeconfig "$KUBECONFIG_PATH")
  if [ "$PROTECTED" = on ] && ! docker port keeplane-control-plane 443/tcp >/dev/null 2>&1; then
    printf 'The keeplane kind cluster has no HTTPS port for the protected release. Delete it with `kind delete cluster --name keeplane` and run again.\n' >&2
    exit 1
  fi
else
  (umask 077 && kind create cluster --name keeplane --image kindest/node:v1.37.0@sha256:a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5 \
    --config "$KIND_CONFIG" --kubeconfig "$KUBECONFIG_PATH" --wait 120s)
fi
python3 - "$KUBECONFIG_PATH" "$RUNTIME_DIR" <<'PY'
import base64
import json
from pathlib import Path
import subprocess
import sys

for namespace in ("keeplane", "supplied-gateway"):
    result = subprocess.run(
        ("kubectl", "--kubeconfig", sys.argv[1], "-n", namespace,
         "get", "deployment", "postgres", "--ignore-not-found", "-o", "json"),
        capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise SystemExit("Could not check the existing PostgreSQL fixture")
    if result.stdout.strip():
        deployment = json.loads(result.stdout)
        env = deployment["spec"]["template"]["spec"]["containers"][0]["env"]
        password = next(item for item in env if item["name"] == "POSTGRES_PASSWORD")
        if password.get("valueFrom", {}).get("secretKeyRef") != {
                "name": "keeplane-gateway-db", "key": "password"}:
            raise SystemExit("Legacy PostgreSQL fixture in " + namespace +
                "; back up and migrate it before rerunning. See docs/guide/gateway-database-secret.md.")
        secret = subprocess.run(
            ("kubectl", "--kubeconfig", sys.argv[1], "-n", namespace,
             "get", "secret", "keeplane-gateway-db", "-o", "json"),
            capture_output=True, text=True, timeout=30)
        name = "gateway-db-password" if namespace == "keeplane" else "supplied-gateway-db-password"
        path = Path(sys.argv[2]) / name
        if secret.returncode or path.read_bytes() != base64.b64decode(json.loads(secret.stdout)["data"]["password"]):
            raise SystemExit("Database password file does not match the existing Secret in " + namespace +
                "; recover the file before setup. See docs/guide/gateway-database-secret.md.")
PY
if [ "$LOAD_PUBLIC_IMAGES" = on ]; then
  kind load docker-image "$PYTHON_IMAGE" "$POSTGRES_IMAGE" "$GATEWAY_IMAGE" \
    keeplane-preview:kind-local --name keeplane
else
  kind load docker-image keeplane-preview:kind-local --name keeplane
fi
if [ "$QWEN" = on ]; then
  docker exec keeplane-control-plane mkdir -p /models
  docker cp "$QWEN_MODEL" "keeplane-control-plane:/models/$(basename "$QWEN_MODEL")"
fi

kubectl --kubeconfig "$KUBECONFIG_PATH" create namespace keeplane --dry-run=client -o yaml |
  kubectl --kubeconfig "$KUBECONFIG_PATH" apply -f -
kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane create secret generic keeplane-first-admin \
  --from-file=first-admin-password="$FIRST_ADMIN_PASSWORD" --dry-run=client -o yaml |
  kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane apply -f -
kubectl --kubeconfig "$KUBECONFIG_PATH" create namespace keeplane-existing --dry-run=client -o yaml |
  kubectl --kubeconfig "$KUBECONFIG_PATH" apply -f -
kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane-existing create secret generic keeplane-first-admin \
  --from-file=first-admin-password="$FIRST_ADMIN_PASSWORD" --dry-run=client -o yaml |
  kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane-existing apply -f -
kubectl --kubeconfig "$KUBECONFIG_PATH" create namespace supplied-gateway --dry-run=client -o yaml |
  kubectl --kubeconfig "$KUBECONFIG_PATH" apply -f -
for NS in keeplane supplied-gateway keeplane-existing; do
  kubectl --kubeconfig "$KUBECONFIG_PATH" -n "$NS" create secret generic keeplane-gateway-keys \
    --from-file=runtime-key="$RUNTIME_DIR/gateway-runtime-key" \
    --from-file=admin-key="$RUNTIME_DIR/gateway-admin-key" \
    --from-file=runtime-key-hash="$RUNTIME_DIR/gateway-runtime-key-hash" \
    --from-file=admin-key-hash="$RUNTIME_DIR/gateway-admin-key-hash" \
    --dry-run=client -o yaml |
    kubectl --kubeconfig "$KUBECONFIG_PATH" -n "$NS" apply -f -
done
for NS in keeplane supplied-gateway; do
  DB_PASSWORD_FILE="$RUNTIME_DIR/gateway-db-password"
  if [ "$NS" = supplied-gateway ]; then
    DB_PASSWORD_FILE="$RUNTIME_DIR/supplied-gateway-db-password"
  fi
  kubectl --kubeconfig "$KUBECONFIG_PATH" -n "$NS" create secret generic keeplane-gateway-db \
    --from-file=password="$DB_PASSWORD_FILE" --dry-run=client -o yaml |
    kubectl --kubeconfig "$KUBECONFIG_PATH" -n "$NS" apply -f -
done
kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane create configmap model-fixture \
  --from-file=mock_model.py=tests/fixtures/mock_model.py --dry-run=client -o yaml |
  kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane apply -f -
kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane create configmap cloud-provider-fixture \
  --from-file=cloud_provider.py=tests/fixtures/cloud_provider.py --dry-run=client -o yaml |
  kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane apply -f -
kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane create secret generic cloud-provider-key \
  --from-file=key="$RUNTIME_DIR/cloud-provider-key" --dry-run=client -o yaml |
  kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane apply -f -
# The fixture provider serves HTTPS with a new test CA and certificate on every
# start, made as deploy/local/up.py makes the Docker preview's (in its own
# folder, so a running Docker preview keeps its own). The CA's private key is
# deleted once it has signed. The app and gateway copies trust the CA through
# trust.extraCaBundle (ConfigMap cloud-provider-ca) beside their system CAs.
TLS_DIR="$RUNTIME_DIR/kind-cloud-provider-tls"
python3 -B - "$ROOT/deploy/local" "$TLS_DIR" <<'PY'
from pathlib import Path
import sys

sys.path.insert(0, sys.argv[1])
from up import preview_tls

preview_tls(Path(sys.argv[2]))
PY
kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane create secret generic cloud-provider-tls \
  --from-file=provider.pem="$TLS_DIR/provider.pem" --from-file=provider.key="$TLS_DIR/provider.key" \
  --from-file=ca.pem="$TLS_DIR/ca.pem" --dry-run=client -o yaml |
  kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane apply -f -
kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane create configmap cloud-provider-ca \
  --from-file=ca.crt="$TLS_DIR/ca.pem" --dry-run=client -o yaml |
  kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane apply -f -
kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane apply -f deploy/local/model-fixture.yaml
kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane apply -f deploy/local/cloud-provider-fixture.yaml
if [ "$QWEN" = on ]; then
  kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane apply -f deploy/local/qwen-runner.yaml
fi
kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane apply -f deploy/local/postgres-fixture.yaml
kubectl --kubeconfig "$KUBECONFIG_PATH" -n supplied-gateway create configmap model-fixture \
  --from-file=mock_model.py=tests/fixtures/mock_model.py --dry-run=client -o yaml |
  kubectl --kubeconfig "$KUBECONFIG_PATH" -n supplied-gateway apply -f -
kubectl --kubeconfig "$KUBECONFIG_PATH" -n supplied-gateway apply -f deploy/local/model-fixture.yaml
kubectl --kubeconfig "$KUBECONFIG_PATH" -n supplied-gateway apply -f deploy/local/postgres-fixture.yaml
kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane rollout restart deployment/model
kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane rollout restart deployment/cloud-provider
kubectl --kubeconfig "$KUBECONFIG_PATH" -n supplied-gateway rollout restart deployment/model
kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane rollout status deployment/model --timeout=120s
kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane rollout status deployment/cloud-provider --timeout=120s
if [ "$QWEN" = on ]; then
  kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane rollout status deployment/qwen --timeout=300s
fi
kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane rollout status deployment/postgres --timeout=120s
kubectl --kubeconfig "$KUBECONFIG_PATH" -n supplied-gateway rollout status deployment/model --timeout=120s
kubectl --kubeconfig "$KUBECONFIG_PATH" -n supplied-gateway rollout status deployment/postgres --timeout=120s

"$HELM_BIN" upgrade --install keeplane deploy/helm/keeplane \
  --kubeconfig "$KUBECONFIG_PATH" --namespace keeplane \
  -f deploy/local/values.yaml --wait --timeout 180s
# The app and gateway copies read the test CA only when they start.
kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane rollout restart deployment/keeplane-app
kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane rollout restart statefulset/keeplane-gateway
kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane rollout status deployment/keeplane-app --timeout=120s
kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane rollout status statefulset/keeplane-gateway --timeout=180s

"$HELM_BIN" upgrade --install supplied-gateway \
  deploy/helm/keeplane/charts/agentgateway-standalone-v1.8.1.tgz \
  --kubeconfig "$KUBECONFIG_PATH" --namespace supplied-gateway \
  -f deploy/local/supplied-gateway-values.yaml --wait --timeout 180s

"$HELM_BIN" upgrade --install keeplane-existing deploy/helm/keeplane \
  --kubeconfig "$KUBECONFIG_PATH" --namespace keeplane-existing \
  -f deploy/local/existing-values.yaml \
  --wait --timeout 180s
kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane-existing rollout restart deployment/keeplane-existing-app
kubectl --kubeconfig "$KUBECONFIG_PATH" -n keeplane-existing rollout status deployment/keeplane-existing-app --timeout=120s

if [ "$PROTECTED" = on ]; then
  KEEPLANE_KUBECONFIG="$KUBECONFIG_PATH" KEEPLANE_RUNTIME_DIR="$RUNTIME_DIR" KEEPLANE_HELM_BIN="$HELM_BIN" \
    python3 -B deploy/local/kind_protected.py install
  # A throwaway CA and app certificate for trying the TLS link (not turned on).
  KEEPLANE_KUBECONFIG="$KUBECONFIG_PATH" KEEPLANE_RUNTIME_DIR="$RUNTIME_DIR" \
    python3 -B deploy/local/kind_protected.py link
fi

printf 'Keeplane local Kubernetes trial: http://127.0.0.1:13000\n'
