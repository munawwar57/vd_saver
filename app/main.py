from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from .api.routes import router
from .errors import ApiError
from .schemas.video import ErrorInfo, ExtractResponse
from .services.extractor import ExtractionService

MAX_BODY_BYTES = 8 * 1024


def error_response(error: ApiError) -> JSONResponse:
    body = ExtractResponse(success=False, platform=error.platform, video_title=error.title,
                           thumbnail=error.thumbnail, error=ErrorInfo(code=error.code, message=error.message))
    return JSONResponse(body.model_dump(), status_code=error.status, headers=error.headers)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.extraction = ExtractionService()
    yield
    app.state.extraction.close()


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


app.include_router(router)
