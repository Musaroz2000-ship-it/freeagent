"""The agent's own browser: Chromium and Playwright inside the E2B sandbox.

``policy`` decides which URLs may be opened, ``daemon`` runs in the sandbox,
``session`` drives it from the server, and ``tools`` exposes the actions to the
agents. Nothing here needs Playwright installed on the server.
"""

from .policy import BrowserBlocked, Decision, UrlPolicy, blocked_address
from .session import BrowserError, BrowserSession, BrowserUnavailable
from .tools import BROWSER_TOOLS, BrowserTools

__all__ = [
    "BROWSER_TOOLS",
    "BrowserBlocked",
    "BrowserError",
    "BrowserSession",
    "BrowserTools",
    "BrowserUnavailable",
    "Decision",
    "UrlPolicy",
    "blocked_address",
]
