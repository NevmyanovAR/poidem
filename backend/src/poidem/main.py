import asyncio
from contextlib import asynccontextmanager, suppress

import anyio
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from poidem import __version__
from poidem.api.errors import register_errors
from poidem.api.middleware import (
    BodyLimitMiddleware,
    ExactHostMiddleware,
    ExceptionBoundaryMiddleware,
    RequestContextMiddleware,
)
from poidem.api.routers import (
    account,
    activity,
    admin_dashboard,
    admin_management,
    connections,
    erasure,
    feedback,
    feedback_moderation,
    health,
    meetings,
    moderation_actions,
    photo_verification,
    places,
    plans,
    reference_data,
    safety,
)
from poidem.db.session import Database
from poidem.services.archive import archive_loop
from poidem.services.media import cleanup_loop
from poidem.services.places import PlacesService
from poidem.settings import Settings, load_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.database = Database(settings)
        app.state.migration_heads = health.migration_heads()
        app.state.settings = settings
        app.state.places = PlacesService(settings)
        app.state.photo_limiter = anyio.CapacityLimiter(2)
        from poidem.services.erasure_recovery import runtime_guard

        try:
            await runtime_guard(app.state.database, settings)
        except Exception:
            await app.state.database.close()
            raise RuntimeError("Проверь хранилище и сверку удалений до запуска API") from None
        cleanup = asyncio.create_task(cleanup_loop(app.state.database, settings))
        archiving = asyncio.create_task(archive_loop(app.state.database))
        try:
            yield
        finally:
            cleanup.cancel()
            archiving.cancel()
            with suppress(asyncio.CancelledError):
                await cleanup
            with suppress(asyncio.CancelledError):
                await archiving
            await app.state.database.close()

    app = FastAPI(
        title="Пойдём? API",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if settings.app_env != "production" else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.app_env != "production" else None,
    )
    register_errors(app)
    app.include_router(health.router)
    app.include_router(reference_data.router)
    app.include_router(account.router)
    app.include_router(erasure.router)
    app.include_router(erasure.public_router)
    app.include_router(admin_dashboard.router)
    app.include_router(admin_management.router)
    app.include_router(admin_management.public_router)
    app.include_router(plans.router)
    app.include_router(places.router)
    app.include_router(photo_verification.router)
    app.include_router(connections.router)
    app.include_router(meetings.router)
    app.include_router(feedback.router)
    app.include_router(feedback_moderation.router)
    app.include_router(activity.router)
    app.include_router(safety.router)
    app.include_router(moderation_actions.router)
    # Последний добавленный middleware оборачивает остальные.
    app.add_middleware(ExceptionBoundaryMiddleware)
    app.add_middleware(BodyLimitMiddleware, photo_max_bytes=settings.photo_max_bytes)
    app.add_middleware(ExactHostMiddleware, allowed_hosts=settings.trusted_hosts)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token", "Idempotency-Key", "X-Account-Context"],
        expose_headers=["X-Request-ID"],
    )
    app.add_middleware(RequestContextMiddleware)
    return app
