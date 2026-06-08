"""
Typed configuration for the UDP impairment proxy (Phase 2).

The proxy does not parse NetProbe++ frames; it only delays, drops, duplicates,
and reorders raw UDP datagrams between a client-facing socket and a server-facing
address, preserving the binary protocol unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SimulatorConfig:
    """Impairment parameters applied symmetrically to both directions."""

    loss_rate: float = 0.0
    """Bernoulli drop probability per scheduled forward (0..1)."""

    delay_min_ms: float = 0.0
    delay_max_ms: float = 0.0
    """Uniform delay in milliseconds before forwarding (inclusive)."""

    duplicate_rate: float = 0.0
    """Probability of scheduling an extra identical copy of a datagram."""

    reorder_probability: float = 0.0
    """Probability of swapping delivery order with the previous pending datagram."""

    enabled: bool = True
    """When false, forward immediately with no impairment."""

    def __post_init__(self) -> None:
        if not 0.0 <= self.loss_rate <= 1.0:
            raise ValueError("loss_rate must be in [0, 1]")
        if not 0.0 <= self.duplicate_rate <= 1.0:
            raise ValueError("duplicate_rate must be in [0, 1]")
        if not 0.0 <= self.reorder_probability <= 1.0:
            raise ValueError("reorder_probability must be in [0, 1]")
        if self.delay_min_ms < 0 or self.delay_max_ms < 0:
            raise ValueError("delays must be non-negative")
        if self.delay_min_ms > self.delay_max_ms:
            raise ValueError("delay_min_ms must be <= delay_max_ms")
