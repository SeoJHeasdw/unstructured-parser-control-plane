"""PDF 한 건의 OCR 호출 통계. 한 쪽에 여러 그림이 있을 수 있고 한 호출이 여러 요청을 보낼 수 있다."""
from dataclasses import dataclass, field
from statistics import median


@dataclass
class OcrCall:
    page: int
    kind: str
    attempts: list[tuple[float, float]] = field(default_factory=list)
    timeouts: int = 0
    rate_limited: int = 0
    server_errors: int = 0
    thought: bool = False

    @property
    def span(self) -> tuple[float, float]:
        return self.attempts[0][0], self.attempts[-1][1]

    @property
    def duration(self) -> float:
        start, end = self.span
        return end - start


def _coverage(spans) -> tuple[int, int]:
    """하나 이상 진행 중인 시간(ms)과 동시에 진행한 최대 건수."""
    events = [(point, delta) for start, end in spans for point, delta in ((start, 1), (end, -1))]
    active = peak = 0
    previous = total = 0.0
    for point, delta in sorted(events):
        if active:
            total += point - previous
        active += delta
        peak = max(peak, active)
        previous = point
    return round(total * 1000), peak


def timing_summary(calls: list[OcrCall], concurrency: int) -> dict[str, int]:
    request_ms, peak = _coverage(attempt for call in calls for attempt in call.attempts)
    active_ms, _ = _coverage(call.span for call in calls)
    slowest = max(calls, key=lambda call: call.duration)
    return {
        "calls": len(calls), "concurrency": concurrency, "peak": peak,
        "page_calls": sum(call.kind == "page" for call in calls),
        "picture_calls": sum(call.kind == "picture" for call in calls),
        "description_calls": sum(call.kind == "description" for call in calls),
        "table_calls": sum(call.kind == "table" for call in calls),
        "request_ms": request_ms, "active_ms": active_ms,
        "median_ms": round(median(call.duration for call in calls) * 1000),
        "slowest_ms": round(slowest.duration * 1000), "slowest_page": slowest.page,
        "retries": sum(len(call.attempts) - 1 for call in calls),
        "timeouts": sum(call.timeouts for call in calls),
        "rate_limited": sum(call.rate_limited for call in calls),
        "server_errors": sum(call.server_errors for call in calls),
        "thoughts": sum(call.thought for call in calls),
    }
