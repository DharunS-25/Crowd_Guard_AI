"""Analysis lifecycle, preview, result pagination, artifacts, and deletion."""

from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict

from crowdguard_contracts.analysis import AnalysisStatus, AnalysisStatusResponse, StartAnalysisRequest
from crowdguard_contracts.results import ArtifactLink, IncidentReview, IncidentReviewUpdate, ResultsResponse

from ..auth import get_owner_id
from ..services.analyses import AnalysisService

router = APIRouter(prefix="/api/v1/analyses", tags=["analyses"])


class PreviewFrameLink(BaseModel):
    model_config = ConfigDict(extra="forbid")
    analysis_id: str
    url: str
    expires_at: datetime


def _service(request: Request) -> AnalysisService:
    return request.app.state.analysis_service


@router.get("", response_model=list[AnalysisStatusResponse])
def list_analyses(
    request: Request,
    owner_id: str = Depends(get_owner_id),
    status: AnalysisStatus | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    return _service(request).list(owner_id=owner_id, status=status, limit=limit, offset=offset)


@router.get("/{analysis_id}", response_model=AnalysisStatusResponse)
def get_analysis(analysis_id: str, request: Request, owner_id: str = Depends(get_owner_id)):
    return _service(request).status(owner_id=owner_id, analysis_id=analysis_id)


@router.post("/{analysis_id}/start", response_model=AnalysisStatusResponse)
def start_analysis(
    analysis_id: str,
    payload: StartAnalysisRequest,
    request: Request,
    owner_id: str = Depends(get_owner_id),
):
    return _service(request).start(owner_id=owner_id, analysis_id=analysis_id, request=payload)


@router.post("/{analysis_id}/cancel", response_model=AnalysisStatusResponse)
def cancel_analysis(analysis_id: str, request: Request, owner_id: str = Depends(get_owner_id)):
    return _service(request).cancel(owner_id=owner_id, analysis_id=analysis_id)


@router.get("/{analysis_id}/preview-frame", response_model=PreviewFrameLink)
def preview_frame(analysis_id: str, request: Request, owner_id: str = Depends(get_owner_id)):
    return _service(request).preview(owner_id=owner_id, analysis_id=analysis_id)


@router.get("/{analysis_id}/results", response_model=ResultsResponse)
def get_results(
    analysis_id: str,
    request: Request,
    owner_id: str = Depends(get_owner_id),
    limit: int = 100,
    cursor: str | None = None,
):
    return _service(request).results(owner_id=owner_id, analysis_id=analysis_id, limit=limit, cursor=cursor)


@router.get("/{analysis_id}/incident-reviews", response_model=list[IncidentReview])
def list_incident_reviews(analysis_id: str, request: Request, owner_id: str = Depends(get_owner_id)):
    return _service(request).incident_reviews(owner_id=owner_id, analysis_id=analysis_id)


@router.post("/{analysis_id}/incident-reviews", response_model=IncidentReview)
def save_incident_review(analysis_id: str, payload: IncidentReviewUpdate, request: Request,
                         owner_id: str = Depends(get_owner_id)):
    return _service(request).save_incident_review(owner_id=owner_id, analysis_id=analysis_id, update=payload)


@router.get("/{analysis_id}/artifacts/{name}", response_model=ArtifactLink)
def get_artifact(
    analysis_id: str,
    name: str,
    request: Request,
    owner_id: str = Depends(get_owner_id),
):
    return _service(request).artifact(owner_id=owner_id, analysis_id=analysis_id, name=name)


@router.delete("/{analysis_id}", status_code=204)
def delete_analysis(analysis_id: str, request: Request, owner_id: str = Depends(get_owner_id)):
    _service(request).delete(owner_id=owner_id, analysis_id=analysis_id)
    return Response(status_code=204)
