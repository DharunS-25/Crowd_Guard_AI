"""Direct-to-S3 upload session endpoints."""

from fastapi import APIRouter, Depends, Header, Request, Response

from crowdguard_contracts.upload import (
    CompleteUploadRequest,
    CompleteUploadResponse,
    CreateUploadRequest,
    CreateUploadResponse,
    PartUrlsRequest,
    PartUrlsResponse,
    UploadSessionResponse,
)

from ..auth import get_owner_id
from ..services.uploads import UploadService

router = APIRouter(prefix="/api/v1/uploads", tags=["uploads"])


def _service(request: Request) -> UploadService:
    return request.app.state.upload_service


@router.post("", response_model=CreateUploadResponse, status_code=201)
def create_upload(
    payload: CreateUploadRequest,
    request: Request,
    owner_id: str = Depends(get_owner_id),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    return _service(request).create(
        owner_id=owner_id, request=payload, idempotency_key=idempotency_key
    )


@router.post("/{upload_id}/part-urls", response_model=PartUrlsResponse)
def create_part_urls(
    upload_id: str,
    payload: PartUrlsRequest,
    request: Request,
    owner_id: str = Depends(get_owner_id),
):
    return _service(request).part_urls(owner_id=owner_id, upload_id=upload_id, request=payload)


@router.get("/{upload_id}", response_model=UploadSessionResponse)
def get_upload(upload_id: str, request: Request, owner_id: str = Depends(get_owner_id)):
    return _service(request).get(owner_id=owner_id, upload_id=upload_id)


@router.post("/{upload_id}/complete", response_model=CompleteUploadResponse)
def complete_upload(
    upload_id: str,
    payload: CompleteUploadRequest,
    request: Request,
    owner_id: str = Depends(get_owner_id),
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
):
    return _service(request).complete(
        owner_id=owner_id,
        upload_id=upload_id,
        request=payload,
        idempotency_key=idempotency_key,
    )


@router.delete("/{upload_id}", status_code=204)
def abort_upload(upload_id: str, request: Request, owner_id: str = Depends(get_owner_id)):
    _service(request).abort(owner_id=owner_id, upload_id=upload_id)
    return Response(status_code=204)
