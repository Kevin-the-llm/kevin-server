# memory-mcp: Kevin's persistent, hand-editable markdown memory.
# Same base and reasoning as image-mcp/Dockerfile. Stdlib plus `mcp`.
# kevin-deploy runs a second copy with MCP_READER=1 for voice.
FROM python:3.15-alpine@sha256:20a82dbc2783112ddb91d1534603f802d222a3e63e593cd002eb2ac534e70211

RUN apk upgrade --no-cache

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && pip uninstall -y pip

COPY server.py .

ENV MCP_HTTP_HOST=0.0.0.0 \
    MCP_HTTP_PORT=9400 \
    MEMORY_DIR=/data/memory

USER 1000:1000
CMD ["python", "server.py"]
