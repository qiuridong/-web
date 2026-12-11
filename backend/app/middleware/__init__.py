"""HTTP 中间件 — 请求体体积限制、CSRF 防护、统一异常处理与请求审计日志。

鉴权通过 FastAPI 依赖注入（``app.deps.CurrentUser`` / ``AgentNode``）完成。

挂载顺序（从外到内）：
  RequestLogMiddleware → ErrorHandler(register_exception_handlers) →
  CSRFMiddleware → BodyLimitMiddleware
"""
