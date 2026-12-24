"""FastAPI application factory. This process never imports core ML or OpenCV."""

from __future__ import annotations

import os
import time

from fastapi import FastAPI, Request, Response
from crowdguard_contracts.monitor import LiveMonitor
from crowdguard_platform.repositories.monitor import MonitorRepository
from fastapi import Depends
from pydantic import BaseModel
from fastapi.exceptions import HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from crowdguard_contracts.errors import ApiError, ErrorCode
from crowdguard_platform.db import Database
from crowdguard_platform.repositories import (
    AnalysisRepository,
    ArtifactRepository,
    AuditRepository,
    JobRepository,
    UploadSessionRepository,
    ZoneConfigRepository,
)
from crowdguard_platform.settings import Settings
from crowdguard_platform.storage.s3 import S3ObjectStore

from .routers.analyses import router as analyses_router
from .routers.uploads import router as uploads_router
from .routers.zone_configs import router as zone_configs_router
from .services.analyses import AnalysisService, AnalysisServiceError
from .services.retention import RetentionService
from .services.uploads import UploadConfig, UploadService, UploadServiceError
from .services.zone_configs import ZoneConfigService, ZoneConfigServiceError
from .auth import get_owner_id
from crowdguard_platform.repositories.workers import WorkerStatusRepository


class WorkerRuntimeStatus(BaseModel):
    online: bool
    validation_ready: bool
    analysis_ready: bool


def create_app(
    *,
    database: Database | None = None,
    object_store=None,
    upload_config: UploadConfig | None = None,
) -> FastAPI:
    database = database or Database(Settings.from_env())
    database.initialize()
    if object_store is None:
        s3_region = os.getenv("CROWDGUARD_S3_REGION") or os.getenv("AWS_REGION", "us-east-1")
        custom_s3_endpoint = os.getenv("CROWDGUARD_S3_ENDPOINT_URL") or None
        object_store = S3ObjectStore(
            bucket=os.getenv("CROWDGUARD_S3_BUCKET", "crowdguard-local"),
            endpoint_url=custom_s3_endpoint or f"https://s3.{s3_region}.amazonaws.com",
            region_name=s3_region,
            addressing_style="auto" if custom_s3_endpoint else "virtual",
        )
    app = FastAPI(title="CrowdGuard API", version="1.0.0")
    cors_origins = [
        origin.strip()
        for origin in os.getenv(
            "CROWDGUARD_CORS_ORIGINS",
            "http://127.0.0.1:4173,http://localhost:4173",
        ).split(",")
        if origin.strip()
    ]
    if any("*" in origin for origin in cors_origins):
        raise ValueError("CROWDGUARD_CORS_ORIGINS must contain exact origins; wildcard origins are forbidden.")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Content-Type", "Idempotency-Key", "X-Owner-ID"],
        max_age=600,
    )
    app.state.database = database
    app.state.object_store = object_store
    app.state.analyses = AnalysisRepository(database)
    app.state.upload_sessions = UploadSessionRepository(database)
    app.state.jobs = JobRepository(database)
    app.state.artifacts = ArtifactRepository(database)
    app.state.audit = AuditRepository(database)
    app.state.zones = ZoneConfigRepository(database)
    app.state.upload_service = UploadService(
        sessions=app.state.upload_sessions,
        analyses=app.state.analyses,
        audit=app.state.audit,
        object_store=object_store,
        config=upload_config or UploadConfig.from_env(),
    )
    app.state.analysis_service = AnalysisService(
        analyses=app.state.analyses,
        zones=app.state.zones,
        jobs=app.state.jobs,
        artifacts=app.state.artifacts,
        audit=app.state.audit,
        object_store=object_store,
    )
    app.state.zone_config_service = ZoneConfigService(zones=app.state.zones)
    app.state.retention_service = RetentionService(analyses=app.state.analyses, object_store=object_store)

    @app.exception_handler(UploadServiceError)
    async def upload_service_error_handler(_request: Request, exc: UploadServiceError):
        return JSONResponse(status_code=exc.status_code, content=exc.error.model_dump(mode="json"))

    @app.exception_handler(AnalysisServiceError)
    async def analysis_service_error_handler(_request: Request, exc: AnalysisServiceError):
        return JSONResponse(status_code=exc.status_code, content=exc.error.model_dump(mode="json"))

    @app.exception_handler(ZoneConfigServiceError)
    async def zone_config_service_error_handler(_request: Request, exc: ZoneConfigServiceError):
        return JSONResponse(status_code=exc.status_code, content=exc.error.model_dump(mode="json"))

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, _exc: RequestValidationError):
        code = ErrorCode.ZONE_CONFIG_INVALID if request.url.path.startswith("/api/v1/zone-configs") else ErrorCode.VALIDATION_ERROR
        message = "Zone configuration is invalid" if code is ErrorCode.ZONE_CONFIG_INVALID else "Request is invalid"
        return JSONResponse(status_code=422, content={"code": code.value, "message": message})

    @app.exception_handler(HTTPException)
    async def http_error_handler(_request: Request, exc: HTTPException):
        code = {
            401: ErrorCode.VALIDATION_ERROR,
            404: ErrorCode.NOT_FOUND,
            409: ErrorCode.INVALID_STATE,
            503: ErrorCode.PROCESSING_FAILED,
        }.get(exc.status_code, ErrorCode.VALIDATION_ERROR)
        message = {
            401: "Owner principal is not authorized",
            404: "Resource was not found",
            409: "Resource state does not allow this operation",
            503: "Service is temporarily unavailable",
        }.get(exc.status_code, "Request could not be completed")
        return JSONResponse(status_code=exc.status_code, content={"code": code.value, "message": message})

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get('/api/v1/runtime', response_model=WorkerRuntimeStatus)
    def runtime(owner_id: str = Depends(get_owner_id)):
        return WorkerStatusRepository(database).status(owner_id)

    @app.get("/api/v1/monitor", response_model=LiveMonitor)
    def monitor(response: Response, owner_id: str = Depends(get_owner_id)):
        response.headers["Cache-Control"] = "private, no-store"
        result = MonitorRepository(database).read(owner_id)
        # Age of the event is measured on the worker/API clock, even when the
        # operator's laptop has a different wall clock.
        now = time.time_ns() // 1_000_000
        for job in result["jobs"]:
            if job["snapshot"] is not None:
                job["snapshot"]["server_time_ms"] = now
        return result

    app.include_router(uploads_router)
    app.include_router(analyses_router)
    app.include_router(zone_configs_router)

    default_openapi = app.openapi

    def stable_error_openapi():
        if app.openapi_schema:
            return app.openapi_schema
        schema = default_openapi()
        error_response = {
            "description": "Stable CrowdGuard API error",
            "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ApiError"}}},
        }
        for path, path_item in schema.get("paths", {}).items():
            if path == "/health":
                continue
            for method, operation in path_item.items():
                if method not in {"get", "post", "put", "patch", "delete"}:
                    continue
                responses = operation.setdefault("responses", {})
                responses["422"] = {**error_response, "description": "Request validation error"}
                for status_code in ("400", "401", "404", "409", "413", "415", "429", "503"):
                    responses.setdefault(status_code, error_response)
        app.openapi_schema = schema
        return schema

    app.openapi = stable_error_openapi
    return app


app = create_app()
