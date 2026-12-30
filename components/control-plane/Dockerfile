FROM python@sha256:2d9aefe2fef018a7eb2c13064c89c71929800fd2e5dccdbf52ea5da5bb8d929a AS core

# The system packages as Alpine serves them on the day of the build; every
# shipped target starts from this stage.
RUN apk upgrade --no-cache

COPY components/control-plane/requirements-account-api.txt /tmp/requirements-account-api.txt
RUN pip install --no-cache-dir -r /tmp/requirements-account-api.txt
# The reader of request records: pinned by hash, pure Python, nothing compiled.
COPY components/control-plane/requirements-records.txt /tmp/requirements-records.txt
RUN pip install --no-cache-dir --only-binary=:all: --require-hashes --no-deps \
    -r /tmp/requirements-records.txt
COPY components/control-plane/ /app/
COPY components/admin-ui/ /ui/
RUN mkdir -p /run/keeplane-secrets /gateway-config \
    && chmod -R a+rX,go-w /app /ui
WORKDIR /app

USER 65532:65532
CMD ["gunicorn", "--config", "config/gunicorn.conf.py", "config.wsgi:application"]

# Optional shared-database package. The default target remains the preview.
FROM python@sha256:2d9aefe2fef018a7eb2c13064c89c71929800fd2e5dccdbf52ea5da5bb8d929a AS postgres-build
USER 0
COPY components/control-plane/licenses/ /usr/share/keeplane/licenses/
COPY components/control-plane/package_postgres.py /tmp/package_postgres.py
# The build tools keep their version and take Alpine's newest revision of it.
RUN apk add --no-cache libpq-dev=18.7-r0 "gcc=~15.2.0" "musl-dev=~1.2.6" \
    && pip install --no-cache-dir setuptools==80.9.0 \
    && python /tmp/package_postgres.py build

FROM core AS postgres
USER 0
COPY --from=postgres-build /usr/share/keeplane /usr/share/keeplane
COPY --from=postgres-build /wheels /wheels
COPY components/control-plane/package_postgres.py /tmp/package_postgres.py
RUN apk add --no-cache libpq=18.7-r0 \
    && pip install --no-index --no-deps --no-cache-dir /wheels/*.whl \
    && python /tmp/package_postgres.py inventory \
    && rm -r /wheels /tmp/package_postgres.py \
    && rm -f /var/cache/apk/APKINDEX.* \
    && python /app/remove_runtime_installers.py
ENV PYTHONDONTWRITEBYTECODE=1
USER 65532:65532

# Optional sign-in dependencies, copied with their original wheel notices.
FROM core AS cli-auth-dependencies
USER 0
RUN pip install --prefix /cli-auth-dependencies/usr/local --ignore-installed --no-cache-dir \
    --only-binary=:all: --require-hashes --no-deps \
    -r /app/requirements-cli-auth.txt

# Shared-database package with CLI sign-in (ADR 028), built on the user's machine.
FROM postgres AS postgres-cli-auth-trial
COPY --from=cli-auth-dependencies /cli-auth-dependencies/usr/local/ /usr/local/

# Optional personal-data detection with its bundled model; never the default build.
# Installed once, with hashes, then copied into the detection targets below.
FROM core AS detection-dependencies
USER 0
RUN pip install --prefix /detection-dependencies/usr/local --ignore-installed --no-cache-dir \
        --only-binary=:all: --require-hashes --no-deps \
        -r /app/requirements-detection.txt
COPY components/control-plane/licenses/personal-data-detection.md \
     components/control-plane/licenses/personal-data-detection.json \
     components/control-plane/licenses/presidio-analyzer-2.2.364-LICENSE.txt \
     /detection-dependencies/usr/share/keeplane/licenses/

# The local SQLite app with CLI sign-in (ADR 028): the hash-pinned sign-in
# packages and their original wheel notices. Built on the user's machine; the
# preview and the detection target below start from it.
FROM core AS sign-in
USER 0
RUN pip install --no-cache-dir --only-binary=:all: --require-hashes --no-deps \
        -r /app/requirements-cli-auth.txt \
    && python /app/remove_runtime_installers.py
USER 65532:65532

# Local SQLite preview or Kubernetes local trial with detection.
FROM sign-in AS detection
COPY --from=detection-dependencies /detection-dependencies/ /
ENV KEEPLANE_PERSONAL_DATA_MODEL=en_core_web_lg

# Shared-database (PostgreSQL) package with detection, for Kubernetes installs.
FROM postgres AS postgres-detection
COPY --from=detection-dependencies /detection-dependencies/ /
ENV KEEPLANE_PERSONAL_DATA_MODEL=en_core_web_lg

# Shared-database package with CLI sign-in and detection.
FROM postgres-cli-auth-trial AS postgres-cli-auth-detection
COPY --from=detection-dependencies /detection-dependencies/ /
ENV KEEPLANE_PERSONAL_DATA_MODEL=en_core_web_lg

# The published server image: PostgreSQL accounts and CLI sign-in. Placed
# before the default target so the default stays the preview.
FROM postgres-cli-auth-trial AS server

# The default target: the local preview, with CLI sign-in (ADR 028).
FROM sign-in AS preview
