FROM docker.io/library/alpine:latest AS base
RUN apk add --no-cache python3 ca-certificates tzdata libgcc libstdc++ \
    && addgroup -S -g 10001 shield \
    && adduser -S -D -H -u 10001 -G shield shield \
    && mkdir -p /var/lib/millenniumshield \
    && chown shield:shield /var/lib/millenniumshield
ENV PATH="/opt/venv/bin:${PATH}" PYTHONPATH=/app/src \
    PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONUTF8=1 \
    MS_DATA=/var/lib/millenniumshield
WORKDIR /app

FROM base AS builder
RUN apk add --no-cache py3-pip && python3 -m venv --without-pip /opt/venv
COPY requirements.lock ./
RUN /usr/bin/python3 -m pip --python /opt/venv install --no-cache-dir --only-binary=:all: -r requirements.lock \
    && /usr/bin/python3 -m pip --python /opt/venv check
COPY manage.py ./
COPY release.sig release.pub ./
COPY src/ ./src/
COPY static/ ./static/
COPY knowledge_base/ ./knowledge_base/
COPY docs/audits/V1_0_CLOSEOUT_SUMMARY.json ./docs/audits/
COPY deploy/podman/entrypoint.sh deploy/podman/health.py ./deploy/podman/
RUN chmod 0644 release.sig release.pub \
    && MS_DATA=/tmp/build-data MS_RELEASE_PUBLIC="$(cat release.pub)" python manage.py shell -c "from millenniumshield.adapters.storage import verify_release; verify_release()" \
    && MS_DATA=/tmp/build-data python manage.py collectstatic --noinput \
    && MS_DATA=/tmp/build-data python manage.py check \
    && python -c "import gunicorn, psycopg, nh3, cryptography"

FROM base AS runtime
COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /app /app
USER 10001:10001
EXPOSE 8780
ENTRYPOINT ["/bin/sh", "/app/deploy/podman/entrypoint.sh"]
CMD ["web"]
