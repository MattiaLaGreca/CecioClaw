"""Telemetry and generation performance metrics for CecioClaw inference."""

from dataclasses import dataclass
from typing import Optional


@dataclass
class GenerationMetrics:
    """Encapsulates execution latency, throughput, and token counts for an LLM turn."""

    ttft_seconds: float = 0.0
    total_duration_seconds: float = 0.0
    generation_duration_seconds: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    tokens_per_second: float = 0.0
    model_name: str = ""

    def __post_init__(self) -> None:
        """Sanitize and auto-compute missing derived fields if needed."""
        if self.generation_duration_seconds == 0.0 and self.total_duration_seconds > self.ttft_seconds:
            self.generation_duration_seconds = max(0.0, self.total_duration_seconds - self.ttft_seconds)

        if self.tokens_per_second == 0.0 and self.completion_tokens > 0:
            dur = self.generation_duration_seconds if self.generation_duration_seconds > 0.0001 else self.total_duration_seconds
            if dur > 0.0001:
                self.tokens_per_second = self.completion_tokens / dur

        if self.total_tokens == 0 and (self.prompt_tokens > 0 or self.completion_tokens > 0):
            self.total_tokens = self.prompt_tokens + self.completion_tokens

    @classmethod
    def compute(
        cls,
        total_duration_seconds: float,
        ttft_seconds: float,
        prompt_tokens: int,
        completion_tokens: int,
        model_name: str = "",
        total_tokens: Optional[int] = None,
    ) -> "GenerationMetrics":
        """Factory method to safely compute GenerationMetrics with zero-division guards."""
        total_dur = max(0.0, float(total_duration_seconds))
        ttft = max(0.0, min(float(ttft_seconds), total_dur))
        gen_dur = max(0.0, total_dur - ttft)

        c_tokens = max(0, int(completion_tokens))
        p_tokens = max(0, int(prompt_tokens))
        t_tokens = int(total_tokens) if total_tokens is not None else (p_tokens + c_tokens)

        # Throughput: tokens generated per second during decode phase
        if gen_dur > 0.0001:
            tok_per_sec = c_tokens / gen_dur
        elif total_dur > 0.0001:
            tok_per_sec = c_tokens / total_dur
        else:
            tok_per_sec = 0.0

        return cls(
            ttft_seconds=ttft,
            total_duration_seconds=total_dur,
            generation_duration_seconds=gen_dur,
            prompt_tokens=p_tokens,
            completion_tokens=c_tokens,
            total_tokens=t_tokens,
            tokens_per_second=tok_per_sec,
            model_name=str(model_name or "").strip(),
        )

    def format_cli(self) -> str:
        """Format metrics as a single discrete terminal line in dim/gray ANSI style with ⚡."""
        ttft_ms = self.ttft_seconds * 1000.0
        prompt_str = f"{self.prompt_tokens:,}"
        model_part = f" · {self.model_name}" if self.model_name else ""
        text = (
            f"⚡ {self.tokens_per_second:.1f} tok/s · TTFT: {ttft_ms:.0f}ms · "
            f"{self.completion_tokens} tok (prompt: {prompt_str}) · "
            f"{self.total_duration_seconds:.2f}s{model_part}"
        )
        return f"\033[90m{text}\033[0m"

    def format_compact(self) -> str:
        """Format metrics as a clean, compact string without ANSI escapes."""
        ttft_ms = self.ttft_seconds * 1000.0
        model_part = f" · {self.model_name}" if self.model_name else ""
        return (
            f"⚡ {self.tokens_per_second:.1f} tok/s · TTFT: {ttft_ms:.0f}ms · "
            f"{self.completion_tokens} tok · {self.total_duration_seconds:.2f}s{model_part}"
        )

    def format_telegram(self) -> str:
        """Format metrics as italic HTML string suitable for Telegram messages."""
        ttft_ms = self.ttft_seconds * 1000.0
        return (
            f"<i>⚡ {self.tokens_per_second:.1f} tok/s · TTFT: {ttft_ms:.0f}ms · "
            f"{self.completion_tokens} tok ({self.total_duration_seconds:.2f}s)</i>"
        )
