# kiwix-mcp: lets the chat model search and read an offline Wikipedia.
# Same base and reasoning as image-mcp/Dockerfile. Stdlib plus `mcp`.
FROM python:3.15-alpine@sha256:20a82dbc2783112ddb91d1534603f802d222a3e63e593cd002eb2ac534e70211

RUN apk upgrade --no-cache

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && pip uninstall -y pip

COPY server.py .

# KIWIX_URL is the kiwix-serve address; kevin-deploy sets it.
ENV MCP_HTTP_HOST=0.0.0.0 \
    MCP_HTTP_PORT=9600

USER 1000:1000
CMD ["python", "server.py"]
