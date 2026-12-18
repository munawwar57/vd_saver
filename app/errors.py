class ApiError(Exception):
    """An expected failure that is returned to the caller as structured JSON."""

    def __init__(self, status, code, message, *, platform=None, title=None, thumbnail=None, headers=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.platform = platform
        self.title = title
        self.thumbnail = thumbnail
        self.headers = headers
