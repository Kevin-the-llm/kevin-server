# image-mcp: the MCP server behind Kevin's image, edit and video tools.
# Alpine because its base carries no unpatched HIGH findings, and this server
# is stdlib plus `mcp` and `httpx`, with no subprocess and no C extension.
FROM python:3.15-alpine@sha256:13776e2caf0d34b5e76aedb7cec8682d4912b694e2cfda15ec7391124c1d211b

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
