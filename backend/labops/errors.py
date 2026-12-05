from __future__ import annotations


class LabOpsError(Exception):
    """带 HTTP 状态码的业务异常。"""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
