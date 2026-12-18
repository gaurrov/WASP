from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import (
    alerts,
    applications,
    auth,
    documents,
    fees,
    findings,
    health,
    journey,
    milestones,
    notifications,
    panels,
    public,
    queues,
    regulatory,
    reports,
    routing,
    security,
    undertakings,
    workflow,
)
from app.config import get_settings
from app.security.middleware import SecurityHeadersMiddleware

settings = get_settings()
if settings.env != "dev" and "dev-only-insecure" in settings.jwt_secret:
    raise RuntimeError("Refusing to start in non-dev environment with default WASP_JWT_SECRET")

app = FastAPI(title="WASP API", version="0.1.0")

app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router, prefix="/api")
app.include_router(auth.router, prefix="/api")
app.include_router(applications.router, prefix="/api")
app.include_router(documents.router, prefix="/api")
app.include_router(findings.router, prefix="/api")
app.include_router(regulatory.router, prefix="/api")
app.include_router(workflow.router, prefix="/api")
app.include_router(alerts.router, prefix="/api")
app.include_router(routing.router, prefix="/api")
app.include_router(queues.router, prefix="/api")
app.include_router(milestones.router, prefix="/api")
app.include_router(panels.router, prefix="/api")
app.include_router(notifications.router, prefix="/api")
app.include_router(journey.router, prefix="/api")
app.include_router(public.router, prefix="/api")
app.include_router(reports.router, prefix="/api")
app.include_router(undertakings.router, prefix="/api")
app.include_router(fees.router, prefix="/api")
app.include_router(security.router, prefix="/api")
