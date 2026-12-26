# inbox -- the one door for what Kevin reads on his own (see server.py).
# Same base as errand-runner. Stdlib only, so there is nothing to install.
# tzdata: reminders are set in local time. Set the zone with the TZ variable.
FROM python:3.15-alpine@sha256:20a82dbc2783112ddb91d1534603f802d222a3e63e593cd002eb2ac534e70211
RUN apk upgrade --no-cache && apk add --no-cache tzdata \
 && pip uninstall -y pip
WORKDIR /app
COPY *.py ./
ENV INBOX_HTTP_HOST=0.0.0.0 \
    INBOX_DB=/data/inbox.db \
    PYTHONUNBUFFERED=1
USER 1000:1000
CMD ["python", "server.py"]
