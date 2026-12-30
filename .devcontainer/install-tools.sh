#!/usr/bin/env bash
# Installs kind, kubectl and Helm, at the versions and checksums the
# repository's kind jobs pin. It installs no Keeplane and starts no cluster.
set -euo pipefail

KIND_VERSION=v0.33.0
KIND_SHA256=aee6151561422756b764a4ae28e7f44cda5af5a9eead3cc9985112b1de8d8e0d
KUBECTL_VERSION=v1.37.0
KUBECTL_SHA256=6129359f4e1f3848a5572ccb0b26cf28b8ca08cef38c95a765b2f64a2c961a2f
HELM_VERSION=v3.19.0
HELM_SHA256=a7f81ce08007091b86d8bd696eb4d86b8d0f2e1b9f6c714be62f82f96a594496

# keeplane.py needs Python and openssl; the base image may not have them.
if ! command -v python3 >/dev/null || ! command -v openssl >/dev/null; then
  sudo apt-get -o Acquire::Retries=5 update -qq
  sudo apt-get -o Acquire::Retries=5 install -y -qq --no-install-recommends python3 openssl >/dev/null
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
cd "$work"

fetch() {
  curl --fail --location -sS --retry 5 --retry-delay 5 --retry-all-errors \
    --retry-max-time 120 --output "$1" "$2"
  echo "$3  $1" | sha256sum --check
}

fetch kind "https://github.com/kubernetes-sigs/kind/releases/download/$KIND_VERSION/kind-linux-amd64" "$KIND_SHA256"
fetch kubectl "https://dl.k8s.io/release/$KUBECTL_VERSION/bin/linux/amd64/kubectl" "$KUBECTL_SHA256"
fetch helm.tar.gz "https://get.helm.sh/helm-$HELM_VERSION-linux-amd64.tar.gz" "$HELM_SHA256"
tar -xzf helm.tar.gz linux-amd64/helm
sudo install -m 0755 kind kubectl linux-amd64/helm /usr/local/bin/
