class HttpError(Exception):
    def __init__(self, status, message, **extra):
        self.status, self.message, self.extra = status, message, extra
