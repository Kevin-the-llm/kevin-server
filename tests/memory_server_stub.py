"""Load memory-mcp/server.py for tests, with the mcp package faked.

server.py decorates its tools at import time. The logic under test (owners,
files, visibility) is plain Python underneath, so a decorator that hands the
function back is enough, and CI needs no install to check a privacy rule.
"""
import importlib.util
import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SECRET = "test-secret-not-a-real-one"


class FakeServer:
    """Stands in for MCPServer: its decorators hand the function back."""

    def __init__(self, *args, **kwargs):
        pass

    def tool(self, *args, **kwargs):
        return lambda function: function

    def custom_route(self, *args, **kwargs):
        return lambda function: function

    def run(self, *args, **kwargs):
        raise AssertionError("tests must never start the server")


class Ctx:
    """What a tool sees: just the request headers."""

    def __init__(self, email=None, secret=SECRET):
        self.headers = {}
        if secret is not None:
            self.headers["X-MCP-Secret"] = secret
        if email is not None:
            self.headers["X-User-Email"] = email


def stub_mcp():
    """Put a fake `mcp` package in sys.modules, once."""
    if "mcp" in sys.modules:
        return
    mcp_package = types.ModuleType("mcp")
    mcp_server = types.ModuleType("mcp.server")
    mcp_server_module = types.ModuleType("mcp.server.mcpserver")
    mcp_server_module.MCPServer = FakeServer
    mcp_server_module.Context = object
    mcp_server.mcpserver = mcp_server_module
    mcp_package.server = mcp_server
    sys.modules["mcp"] = mcp_package
    sys.modules["mcp.server"] = mcp_server
    sys.modules["mcp.server.mcpserver"] = mcp_server_module


OWNERS = "alex@example.com"


def load_server(module_name, memory_directory, secret=SECRET, reader=False,
                owners=OWNERS):
    """Import server.py with its settings pointed at a scratch directory.

    The server reads its environment at import time, so the variables are set
    before the module object is created and removed again after.
    """
    stub_mcp()
    os.environ["MEMORY_DIR"] = memory_directory
    os.environ["MCP_TRUSTED_SECRET"] = secret
    os.environ["MEMORY_OWNERS"] = owners
    if reader:
        os.environ["MCP_READER"] = "1"
    try:
        spec = importlib.util.spec_from_file_location(
            module_name, os.path.join(ROOT, "memory-mcp", "server.py"))
        server = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = server
        spec.loader.exec_module(server)
    finally:
        os.environ.pop("MCP_READER", None)
        os.environ.pop("MCP_TRUSTED_SECRET", None)
        os.environ.pop("MEMORY_OWNERS", None)
    return server
