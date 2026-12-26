# home-guard: the chat's Home Assistant tools, with to-do lists for owners only.
# Standard library only, so pip is removed and nothing is installed.
FROM python:3.15-alpine@sha256:13776e2caf0d34b5e76aedb7cec8682d4912b694e2cfda15ec7391124c1d211b
RUN apk upgrade --no-cache \
 && pip uninstall -y pip
WORKDIR /app
COPY server.py .
USER 1000:1000
ENV HOME_GUARD_HOST=0.0.0.0 \
    HOME_GUARD_PORT=9810 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
CMD ["python", "server.py"]
