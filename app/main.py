import asyncio
import hmac
import os
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import APIRouter, Depends, FastAPI, Request, Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException

from .errors import ApiError
from .platforms import extract

MAX_BODY_BYTES = 8 * 1024
REQUEST_TIMEOUT_SECONDS = 25


class ExtractRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2048)


class VideoFormat(BaseModel):
    quality: str | None
    width: int | None
    height: int | None
    format: str
    size_bytes: int | None
    url: str


class ErrorInfo(BaseModel):
    code: str
    message: str


class ExtractResponse(BaseModel):
    success: bool
    platform: str | None = None
    video_title: str | None = None
    thumbnail: str | None = None
    available_formats: list[VideoFormat] = []
    download_url: str | None = None
    error: ErrorInfo | None = None


def error_response(error: ApiError) -> JSONResponse:
    body = ExtractResponse(success=False, platform=error.platform, video_title=error.title,
                           thumbnail=error.thumbnail, error=ErrorInfo(code=error.code, message=error.message))
    return JSONResponse(body.model_dump(), status_code=error.status, headers=error.headers)


# Fixed one-minute window per valid API key, held in memory (per server instance).
_windows: dict[str, tuple[int, int]] = {}


def authorize(key: str | None = Security(APIKeyHeader(name="X-API-Key", auto_error=False))) -> None:
    valid = [k.strip() for k in os.getenv("API_KEYS", "").split(",") if k.strip()]
    if not valid:
        raise ApiError(503, "server_misconfigured", "No API keys are configured on this server.")
    # Compare against every key so timing does not reveal which one matched.
    if not any([hmac.compare_digest((key or "").encode(), k.encode()) for k in valid]):
        raise ApiError(401, "unauthorized", "A valid X-API-Key header is required.")

    now = int(time.time())
    window, count = _windows.get(key, (0, 0))
    if window != now // 60:
        window, count = now // 60, 0
    if count >= int(os.getenv("RATE_LIMIT_PER_MINUTE", "60")):
        raise ApiError(429, "rate_limited", "Too many requests. Try again shortly.",
                       headers={"Retry-After": str(60 - now % 60)})
    _windows[key] = (window, count + 1)


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with httpx.AsyncClient(timeout=10, follow_redirects=False, trust_env=False) as client:
        app.state.client = client
        yield


app = FastAPI(title="vd_saver API", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def limit_body(request: Request, call_next):
    if request.method in ("POST", "PUT", "PATCH"):
        length = request.headers.get("content-length", "")
        if not length.isdigit():
            return error_response(ApiError(411, "invalid_request", "A Content-Length header is required."))
        if int(length) > MAX_BODY_BYTES:
            return error_response(ApiError(413, "invalid_request", "The request body is too large."))
    return await call_next(request)


@app.exception_handler(ApiError)
async def on_api_error(_: Request, exc: ApiError):
    return error_response(exc)


@app.exception_handler(RequestValidationError)
async def on_validation_error(_: Request, exc: RequestValidationError):
    return error_response(ApiError(
        422, "invalid_request", 'Send JSON like {"url": "https://..."} with a URL of at most 2048 characters.'))


@app.exception_handler(HTTPException)
async def on_http_error(_: Request, exc: HTTPException):
    return error_response(ApiError(exc.status_code, "http_error", str(exc.detail), headers=exc.headers))


@app.exception_handler(Exception)
async def on_unexpected_error(_: Request, exc: Exception):
    return error_response(ApiError(500, "internal_error", "Unexpected server error."))


@app.get("/", include_in_schema=False)  # hosting platforms probe the root path
@app.get("/health")
async def health():
    return {"status": "ok"}


api = APIRouter(prefix="/api/v1", dependencies=[Depends(authorize)])


@api.post("/extract", response_model=ExtractResponse)
async def extract_video(body: ExtractRequest, request: Request):
    try:
        async with asyncio.timeout(REQUEST_TIMEOUT_SECONDS):
            result = await extract(request.app.state.client, body.url.strip())
    except TimeoutError:
        raise ApiError(504, "upstream_timeout", "The platform took too long to respond.") from None
    return ExtractResponse(success=True, **result)


app.include_router(api)
