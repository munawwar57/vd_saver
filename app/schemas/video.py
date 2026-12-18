"""Request and response bodies.

The Android app depends on `ExtractResponse`. Strict JSON parsers fail on unknown fields, so never add fields to
it. New information goes into `DetailedExtractResponse`, which a client has to ask for.
"""

from pydantic import BaseModel, Field


class ExtractRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    details: bool = False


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


class DetailedVideoFormat(VideoFormat):
    format_id: str
    has_video: bool
    has_audio: bool


class DetailedExtractResponse(ExtractResponse):
    available_formats: list[DetailedVideoFormat] = []
    duration: float | None = None
