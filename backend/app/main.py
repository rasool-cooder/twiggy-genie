"""Main FastAPI application entry point for Twiggy Genie.

Serves:
- Twiggy Commerce REST API (`/api/...`)
- Required Evaluation Token Endpoint (`POST /api/eval/token`)
- Authenticated Remote MCP Server over Streamable HTTP (`/mcp`, zero redirect)
- Genie AI Streaming Chat (`/api/chat/stream`)
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.routing import Route

from app.config import get_settings
from app.database import init_db
from app.mcp_server import create_mcp_asgi_and_manager
from app.routers import auth_router, cart_router, catalog_router, chat_router, order_router


class _MCPDispatchEndpoint:
    """Raw ASGI endpoint wrapper so Starlette routes /mcp and /mcp/ with zero redirect."""

    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        await self.asgi_app(scope, receive, send)


def create_app() -> FastAPI:
    settings = get_settings()
    mcp_asgi_app, session_manager = create_mcp_asgi_and_manager()

    @asynccontextmanager
    async def lifespan(fastapi_app: FastAPI):
        init_db()
        # Start the official MCP SDK Streamable HTTP session manager for the app lifetime.
        async with session_manager.run():
            yield

    fastapi_app = FastAPI(
        title="Twiggy Genie API & MCP Server",
        description="AI-powered food ordering backend, Streamable HTTP MCP server, and Genie agent.",
        version="1.0.0",
        lifespan=lifespan,
    )

    fastapi_app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Mcp-Session-Id"],
    )

    # Register Commerce & Chat REST routers
    fastapi_app.include_router(auth_router.router)
    fastapi_app.include_router(catalog_router.router)
    fastapi_app.include_router(cart_router.router)
    fastapi_app.include_router(order_router.router)
    fastapi_app.include_router(chat_router.router)

    # Direct ASGI dispatch for exact `/mcp` and `/mcp/` (avoids 307 redirect on POST!)
    endpoint = _MCPDispatchEndpoint(mcp_asgi_app)
    fastapi_app.router.routes.append(
        Route("/mcp", endpoint=endpoint, methods=["GET", "POST", "DELETE", "OPTIONS"], include_in_schema=False)
    )
    fastapi_app.router.routes.append(
        Route("/mcp/", endpoint=endpoint, methods=["GET", "POST", "DELETE", "OPTIONS"], include_in_schema=False)
    )

    @fastapi_app.get("/health", tags=["health"])
    def health_check() -> dict:
        return {
            "status": "ok",
            "service": "twiggy-genie",
            "mcp_endpoint": "/mcp",
            "gemini_configured": bool(settings.gemini_api_key),
        }

    return fastapi_app


app = create_app()
