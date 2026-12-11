"""脚本子进程执行协议与实时日志通道。

子进程入口位于 ``backend/sandbox_runner.py``（独立于 ``app/`` 包树以实现导入路径隔离）。

子模块：
- process.py        沙箱子进程运行器、异常退出诊断与结果安全序列化
- stdio_protocol.py stdin/stdout JSON 协议（__RUN_RESULT__ 标记）
- log_broker.py     实时日志内存分发器（供 SSE 订阅）
"""
