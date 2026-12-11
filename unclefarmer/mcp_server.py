"""Opt-in local MCP transport. No network or SDK initialization on the normal startup path."""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import secrets
import socket
import threading
from collections.abc import Awaitable, Callable, Sequence
from concurrent.futures import Future
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

type Call = Callable[[Callable[[Any], Any]], Awaitable[Any]]
HOST = "127.0.0.1"
PORT = 8765
ENDPOINT = f"http://{HOST}:{PORT}/mcp"


def _token_path() -> Path:
    """A per-installation credential in this Windows user's local app data."""
    from . import paths

    local = os.environ.get("LOCALAPPDATA")
    if not local:
        raise OSError("Windows local app data folder is unavailable.")
    installation = os.path.normcase(os.path.realpath(paths.SETTINGS))
    key = hashlib.sha256(os.fsencode(installation)).hexdigest()
    return Path(local) / "Uncle Farmer" / "mcp" / (key + ".token")


def _load_token() -> str:
    from . import jsonio

    path = _token_path()
    try:
        saved = path.read_text(encoding="ascii").strip()
    except (FileNotFoundError, UnicodeError):
        saved = ""
    if re.fullmatch(r"[A-Za-z0-9_-]{43}", saved):
        return saved
    token = secrets.token_urlsafe(32)
    jsonio.save_text(str(path), token, encoding="ascii")
    return token


def create_server(call: Call, port: int = PORT) -> FastMCP:
    from mcp.server.fastmcp import FastMCP
    from mcp.server.transport_security import TransportSecuritySettings
    from mcp.types import ContentBlock, Tool
    from jsonschema import Draft202012Validator, ValidationError
    from . import mcp_actions, mcp_commands, mcp_config, mcp_live, mcp_team

    class BotMCP(FastMCP):
        # FastMCP normally accepts extra arguments and coerces strings to booleans and numbers.
        # A misspelled "check" must never turn a preview into a purchase.
        async def list_tools(self) -> list[Tool]:
            tools = await super().list_tools()
            for tool in tools:
                tool.inputSchema["additionalProperties"] = False
                if tool.name not in validators:
                    validators[tool.name] = Draft202012Validator(tool.inputSchema)
            return tools

        async def call_tool(self, name: str, arguments: dict[str, Any]) -> Sequence[ContentBlock] | dict[str, Any]:
            if not validators:
                await self.list_tools()
            if name not in validators:
                raise ValueError("Unknown bot tool.")
            try:
                validators[name].validate(arguments)  # pyright: ignore[reportUnknownMemberType] - untyped overload
            except ValidationError as problem:
                detail = problem.message if problem.validator in ("required", "additionalProperties") else problem.validator
                raise ValueError(f"Invalid arguments for {name} at {problem.json_path}: {detail}")
            return await super().call_tool(name, arguments)

    validators: dict[str, Draft202012Validator] = {}
    server = BotMCP(
        "Uncle Farmer", host=HOST, port=port, stateless_http=True, json_response=True, log_level="WARNING",
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True, allowed_hosts=[f"{HOST}:{port}"], allowed_origins=[]),
    )
    for module in (mcp_actions, mcp_commands, mcp_config, mcp_live, mcp_team):
        module.register(server, call)
    return server


def authenticated(server: FastMCP, token: str, active: Callable[[], bool]):
    from starlette.requests import Request
    from starlette.responses import PlainTextResponse
    from starlette.types import Receive, Scope, Send

    app = server.streamable_http_app()
    expected = f"Bearer {token}".encode()

    async def serve(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = Request(scope).headers
            credentials = headers.getlist("authorization")
            if "origin" in headers or not active():
                await PlainTextResponse("Forbidden", 403)(scope, receive, send)
                return
            if len(credentials) != 1 or not secrets.compare_digest(credentials[0].encode(), expected):
                await PlainTextResponse("Bearer token required", 401, headers={"WWW-Authenticate": "Bearer"})(
                    scope, receive, send)
                return
        await app(scope, receive, send)

    return serve


class BotServer:
    """Owned by the main frame. A worker serializes stop/start without ever joining on wx."""

    def __init__(self, frame: Any, on_error: Callable[[str], None], *, port: int = PORT):
        self.frame = frame
        self.on_error = on_error
        self.port = port
        self.token = ""
        self.worker: threading.Thread | None = None
        self._lock = threading.Lock()
        self._server: Any = None

    def start(self) -> None:
        with self._lock:
            if self.token:
                return
            try:
                self.token = _load_token()
            except OSError as exc:
                self.on_error(f"Couldn't load or save the MCP access token: {exc}")
                return
            if self.worker is None:
                self.worker = threading.Thread(target=self._run, name="Uncle Farmer MCP", daemon=True)
                try:
                    self.worker.start()
                except RuntimeError as exc:
                    self.token = ""
                    self.worker = None
                    self.on_error(str(exc))

    def stop(self, *, revoke: bool = False) -> None:
        with self._lock:
            self.token = ""
            if self._server is not None:
                self._server.should_exit = True
            if revoke:
                _token_path().unlink(missing_ok=True)

    def _run(self) -> None:
        import wx

        while True:
            with self._lock:
                token = self.token
                if not token:
                    self.worker = None
                    return
            try:
                asyncio.run(self._serve(token))
                failure = "Server stopped unexpectedly."
            except (Exception, SystemExit) as exc:
                failure = str(exc) or type(exc).__name__
            with self._lock:
                self._server = None
                if self.token == token:
                    self.token = ""
                    wx.CallAfter(self._failed, failure)

    def _failed(self, message: str) -> None:
        if not self.token and not self.frame.destroyed:
            self.on_error(message)

    async def _serve(self, token: str) -> None:
        import uvicorn
        from uvicorn.protocols.http.h11_impl import H11Protocol

        async def call(fn: Callable[[Any], Any]) -> Any:
            return await self._call(token, fn)

        with socket.socket() as sock:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind((HOST, self.port))
            sdk = create_server(call, self.port)
            app = authenticated(sdk, token, lambda: self.token == token)
            config = uvicorn.Config(app, host=HOST, port=self.port, log_config=None, access_log=False,
                                    http=H11Protocol, ws="none", loop="none", lifespan="on",
                                    timeout_graceful_shutdown=2, limit_concurrency=32)
            server = uvicorn.Server(config)
            with self._lock:
                if self.token != token:
                    return
                self._server = server
            await server.serve(sockets=[sock])

    async def _call(self, token: str, fn: Callable[[Any], Any]) -> Any:
        import wx

        pending: Future[Any] = Future()

        def dispatch() -> None:
            if not pending.set_running_or_notify_cancel():
                return
            try:
                if not token or token != self.token or self.frame.destroyed:
                    raise ValueError("MCP server is disabled.")
                if not self.frame.IsEnabled():
                    raise ValueError("Close the active bot dialog before using this tool.")
                pending.set_result(fn(self.frame))
            except Exception as exc:
                pending.set_exception(exc)

        wx.CallAfter(dispatch)
        try:
            return await asyncio.wait_for(asyncio.wrap_future(pending), timeout=15)
        except TimeoutError:
            if pending.cancel():
                raise ValueError("The bot did not respond. The queued action was cancelled.")
            return await asyncio.wrap_future(pending)
        except asyncio.CancelledError:
            pending.cancel()
            raise
