from __future__ import annotations

import asyncio
import socket


class SshTunnelManager:
    def __init__(self) -> None:
        self.process: asyncio.subprocess.Process | None = None
        self.local_port: int | None = None

    async def open(self, user: str, host: str, local_port: int, remote_socket: str) -> int:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", local_port))
        target = f"{user}@{host}"
        args = ["ssh", "-N", "-T", "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=3", "-L", f"127.0.0.1:{local_port}:{remote_socket}", target]
        self.process = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        self.local_port = local_port
        deadline = asyncio.get_running_loop().time() + 10
        while asyncio.get_running_loop().time() < deadline:
            if self.process.returncode is not None:
                error = (await self.process.stderr.read()).decode(errors="replace") if self.process.stderr else "ssh exited"
                raise RuntimeError(f"SSH tunnel failed: {error.strip()}")
            try:
                _, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", local_port), .3)
            except (OSError, TimeoutError):
                await asyncio.sleep(.1)
                continue
            writer.close()
            await writer.wait_closed()
            return local_port
        raise TimeoutError("SSH 隧道未就绪，请检查主机地址和密钥登录配置")

    async def close(self) -> None:
        if self.process and self.process.returncode is None:
            self.process.terminate()
            try:
                await asyncio.wait_for(self.process.wait(), timeout=2)
            except asyncio.TimeoutError:
                self.process.kill()
                await self.process.wait()
        self.process = None
        self.local_port = None
