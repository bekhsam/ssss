from __future__ import annotations

import time
from collections import deque
from typing import Callable


class Budget:
    """Caps committee runs per hour and tokens per UTC day."""

    def __init__(self, max_per_hour: int, daily_tokens: int, clock: Callable[[], float] = time.time) -> None:
        self._max_h, self._daily, self._clock = max_per_hour, daily_tokens, clock
        self._runs: deque[float] = deque()
        self._day = int(clock() // 86400)
        self._used = 0

    def _roll(self) -> None:
        now = self._clock()
        while self._runs and now - self._runs[0] >= 3600:
            self._runs.popleft()
        if int(now // 86400) != self._day:
            self._day, self._used = int(now // 86400), 0

    def allow(self) -> bool:
        self._roll()
        return len(self._runs) < self._max_h and self._used < self._daily

    def start_run(self) -> None:
        self._runs.append(self._clock())

    def charge(self, tokens: int) -> None:
        self._roll()
        self._used += tokens

    @property
    def tokens_today(self) -> int:
        self._roll()
        return self._used
