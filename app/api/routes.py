"""The versioned API. Extraction itself lives in `app.services`."""

from fastapi import APIRouter, Depends, Request

from ..core.security import authorize
from ..schemas.video import DetailedExtractResponse, ExtractRequest, ExtractResponse

router = APIRouter(prefix="/api/v1", dependencies=[Depends(authorize)])


@router.post("/extract", response_model=None)
async def extract_video(body: ExtractRequest, request: Request) -> ExtractResponse:
    result = await request.app.state.extraction.extract(body.url.strip(), body.details)
    return (DetailedExtractResponse if body.details else ExtractResponse)(success=True, **result)
