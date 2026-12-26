"""settings.py -- the settings that server.py and kevin.py share."""
import os

TRUSTED_SECRET = os.environ.get("MCP_TRUSTED_SECRET", "")
CHAT_URL = os.environ.get("CHAT_URL", "").rstrip("/")
CHAT_SERVER = os.environ.get("CHAT_SERVER", "librechat")
# LibreChat turns away a client that does not look like a browser.
USER_AGENT = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/130.0.0.0 Safari/537.36")
