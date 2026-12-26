from dataclasses import dataclass
from secrets import token_hex



@dataclass(frozen=True)
class TraceContext:
    trace_id: str
    span_id: str
    parent_span_id: str | None = None

    @classmethod
    def new_root(cls) -> "TraceContext":
        return cls(trace_id=token_hex(16), span_id=token_hex(8))

    def new_child(self) -> "TraceContext":
        return TraceContext(
            trace_id=self.trace_id,
            span_id=token_hex(8),
            parent_span_id=self.span_id,
        )
