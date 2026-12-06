# errand-runner -- background errands for Kevin (see server.py).
# Alpine carries no unpatched HIGH findings, and this service is stdlib plus
# `mcp`, with no subprocess and no C extension of its own.
FROM python:3.15-alpine@sha256:20a82dbc2783112ddb91d1534603f802d222a3e63e593cd002eb2ac534e70211
# tzdata: reminders, quiet hours and nudge hours are local times. Without the
# zone files the runner thinks in UTC. Set the zone with the TZ variable.
RUN apk upgrade --no-cache && apk add --no-cache tzdata
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && pip uninstall -y pip
COPY *.py zips.txt ./
ENV MCP_HTTP_HOST=127.0.0.1 \
    ERRAND_DB=/data/errands.db \
    PYTHONUNBUFFERED=1
USER 1000:1000
CMD ["python", "server.py"]
