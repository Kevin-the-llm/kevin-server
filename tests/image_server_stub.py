"""Load image-mcp/server.py for tests, with the mcp and httpx packages faked.

The tests then replace the parts that would touch ComfyUI, Ollama or the
network, so nothing here needs a GPU or an install.
"""
import importlib.util
import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IMAGE_DIRECTORY = os.path.join(ROOT, "image-mcp")
sys.path.insert(0, IMAGE_DIRECTORY)


class Image:
    """Stands in for mcp's Image: keeps the bytes and the format."""

    def __init__(self, data=None, format=None):
        self.data = data
        self.format = format


class FakeServer:
    """Stands in for MCPServer: its decorators hand the function back."""

    def __init__(self, *args, **kwargs):
        pass

    def tool(self, *args, **kwargs):
        return lambda function: function

    def custom_route(self, *args, **kwargs):
        return lambda function: function


class Ctx:
    """A tool call's context: only the HTTP headers matter here."""

    def __init__(self, headers):
        self.headers = headers


def load_server():
    """Import server.py with mcp and httpx stubbed out -> the module."""
    mcp_package = types.ModuleType("mcp")
    mcp_server = types.ModuleType("mcp.server")
    mcp_server_module = types.ModuleType("mcp.server.mcpserver")
    mcp_server_module.MCPServer = FakeServer
    mcp_server_module.Image = Image
    mcp_server_module.Context = object
    fakes = {
        "mcp": mcp_package,
        "mcp.server": mcp_server,
        "mcp.server.mcpserver": mcp_server_module,
        "httpx": types.ModuleType("httpx"),
    }
    saved = {}
    for name in fakes:
        saved[name] = sys.modules.get(name)
    sys.modules.update(fakes)
    try:
        spec = importlib.util.spec_from_file_location(
            "image_server", os.path.join(IMAGE_DIRECTORY, "server.py"))
        server = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(server)
    finally:
        for name, module in saved.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module
    return server
