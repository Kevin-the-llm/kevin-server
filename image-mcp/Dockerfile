# image-mcp: the MCP server behind Kevin's image, edit and video tools.
# Alpine because its base carries no unpatched HIGH findings, and this server
# is stdlib plus `mcp` and `httpx`, with no subprocess and no C extension.
FROM python:3.15-alpine@sha256:20a82dbc2783112ddb91d1534603f802d222a3e63e593cd002eb2ac534e70211

# The one unpinned input: Alpine keeps only the current version of each
# package, so a pinned `apk add pkg=x` breaks as soon as a fix ships.
RUN apk upgrade --no-cache

WORKDIR /app

COPY requirements.txt .
# pip is not needed at run time, and its vendored packages show up in scans.
RUN pip install --no-cache-dir -r requirements.txt \
 && pip uninstall -y pip

COPY server.py gpu_swap.py video.py content_check.py edit_safe.py ./

ENV MCP_HTTP_HOST=0.0.0.0 \
    MCP_HTTP_PORT=9300

USER 65534:65534
CMD ["python", "server.py"]
