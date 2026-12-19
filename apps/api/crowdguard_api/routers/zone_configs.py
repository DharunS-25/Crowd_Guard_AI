"""Versioned owner-scoped zone configuration endpoints."""

from fastapi import APIRouter, Depends, Query, Request

from crowdguard_contracts.analysis import ZoneConfigCreate, ZoneConfigResponse

from ..auth import get_owner_id
from ..services.zone_configs import ZoneConfigService

router = APIRouter(prefix="/api/v1/zone-configs", tags=["zone-configs"])


def _service(request: Request) -> ZoneConfigService:
    return request.app.state.zone_config_service


@router.post("", response_model=ZoneConfigResponse, status_code=201)
def create_zone_config(
    payload: ZoneConfigCreate,
    request: Request,
    owner_id: str = Depends(get_owner_id),
):
    return _service(request).create(owner_id=owner_id, request=payload)


@router.get("", response_model=list[ZoneConfigResponse])
def list_zone_configs(
    request: Request,
    owner_id: str = Depends(get_owner_id),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    return _service(request).list(owner_id=owner_id, limit=limit, offset=offset)


@router.get("/{config_id}", response_model=ZoneConfigResponse)
def get_zone_config(
    config_id: str,
    request: Request,
    owner_id: str = Depends(get_owner_id),
    version: int | None = None,
):
    return _service(request).get(owner_id=owner_id, config_id=config_id, version=version)
