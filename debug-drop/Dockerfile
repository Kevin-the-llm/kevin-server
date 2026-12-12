# debug-drop: keeps the debug reports a person sends from the Kevin apps.
# Same base as the other services. Python's standard library only.
FROM python:3.15-alpine@sha256:20a82dbc2783112ddb91d1534603f802d222a3e63e593cd002eb2ac534e70211

RUN apk upgrade --no-cache \
 && pip uninstall -y pip

WORKDIR /app
COPY server.py .

# CHAT_URL (the chat server) and READ_KEY_SHA256 come from kevin-deploy.
ENV PYTHONDONTWRITEBYTECODE=1 \
    DATA_DIR=/data/reports \
    PORT=9900

USER 1000:1000
CMD ["python", "server.py"]
