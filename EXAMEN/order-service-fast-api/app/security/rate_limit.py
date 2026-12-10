"""Límite de creación de pedidos por usuario (ventana deslizante en memoria).

Mitiga la saturación de Order Service por un mismo usuario. Al estar en
memoria, el límite es por instancia; con varias réplicas debería moverse a
un almacén compartido (por ejemplo Redis) o al API Gateway.
"""

import time
from collections import deque


class SlidingWindowLimiter:

    def __init__(self, limit: int, window_seconds: float = 60.0):
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = {}

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        hits = self._hits.setdefault(key, deque())
        while hits and now - hits[0] >= self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            return False
        hits.append(now)
        return True
