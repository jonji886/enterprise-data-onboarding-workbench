from __future__ import annotations

import threading
import time


class LoginThrottle:
    """登录失败限流（进程内）。

    单实例部署足够：按 (ip, email) 计数，窗口内失败超过阈值后锁定一段时间。
    多实例部署需要换成 Redis 等共享存储，这一点在 docs/SECURITY.md 里明确标注，
    不做「看起来像分布式限流」的实现。
    """

    def __init__(self, max_attempts: int = 5, lockout_seconds: int = 300) -> None:
        self.max_attempts = max(1, max_attempts)
        self.lockout_seconds = max(1, lockout_seconds)
        self._lock = threading.Lock()
        self._failures: dict[str, list[float]] = {}
        self._locked_until: dict[str, float] = {}

    def _now(self) -> float:
        return time.monotonic()

    def retry_after(self, key: str) -> int:
        """返回剩余锁定秒数；0 表示未锁定。"""
        with self._lock:
            until = self._locked_until.get(key)
            if not until:
                return 0
            remaining = until - self._now()
            if remaining <= 0:
                self._locked_until.pop(key, None)
                self._failures.pop(key, None)
                return 0
            return int(remaining) + 1

    def register_failure(self, key: str) -> int:
        """记录一次失败，返回剩余可尝试次数（0 表示本次触发锁定）。"""
        with self._lock:
            now = self._now()
            window = [t for t in self._failures.get(key, []) if now - t < self.lockout_seconds]
            window.append(now)
            self._failures[key] = window
            if len(window) >= self.max_attempts:
                self._locked_until[key] = now + self.lockout_seconds
                self._failures[key] = []
                return 0
            return self.max_attempts - len(window)

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)
            self._locked_until.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._failures.clear()
            self._locked_until.clear()


def make_throttle(max_attempts: int, lockout_seconds: int) -> LoginThrottle:
    return LoginThrottle(max_attempts=max_attempts, lockout_seconds=lockout_seconds)
