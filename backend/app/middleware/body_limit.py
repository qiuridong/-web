"""Bound request bodies before route/form parsing (including chunked bodies)."""
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse


class BodyLimitMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in {"GET", "HEAD", "OPTIONS"}:
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        headers = dict(scope.get("headers", []))
        content_type = headers.get(b"content-type", b"").split(b";", 1)[0].strip().lower()
        uploads = {"/api/v1/scripts/upload", "/api/v1/settings/backup/import", "/api/scripts/upload"}
        if path in uploads and content_type not in {
            b"multipart/form-data", b"application/zip", b"application/x-zip-compressed",
        }:
            return await JSONResponse({"error": {"code": "UNSUPPORTED_MEDIA_TYPE",
                "message": "上传仅接受 multipart/form-data 或 ZIP"}}, status_code=415)(scope, receive, send)
        limit = 64 * 1024 * 1024 if path.endswith("/backup/import") else 8 * 1024 * 1024
        if "/auth/" in path:
            limit = 16384
        try:
            declared = int(headers.get(b"content-length", b"0"))
        except ValueError:
            declared = -1
        if declared < 0 or declared > limit:
            return await JSONResponse({"error": {"code": "PAYLOAD_TOO_LARGE",
                "message": "请求体超过允许大小"}}, status_code=413)(scope, receive, send)
        consumed = 0
        exceeded = False
        replaced = False

        async def bounded_receive():
            nonlocal consumed, exceeded
            message = await receive()
            if message["type"] == "http.request":
                consumed += len(message.get("body", b""))
                if consumed > limit:
                    exceeded = True
                    raise HTTPException(413, "请求体超过允许大小")
            return message

        async def bounded_send(message):
            nonlocal replaced
            if exceeded:
                if not replaced:
                    replaced = True
                    await JSONResponse({"error": {"code": "PAYLOAD_TOO_LARGE",
                        "message": "请求体超过允许大小"}}, status_code=413)(scope, receive, send)
                return
            await send(message)

        try:
            await self.app(scope, bounded_receive, bounded_send)
        except Exception:
            if not exceeded:
                raise
            await bounded_send({})
