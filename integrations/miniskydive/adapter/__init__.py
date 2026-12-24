from .client import MiniSkydiveClient
from .speculative import CorrectionResult, SpeculativeCommand, detect_correction, match_speculative_command
from .wakeword import DisabledWakeWordProvider, PhraseWakeWordAdapter, WakeWordHit, WakeWordProvider

__all__ = [
    "CorrectionResult",
    "DisabledWakeWordProvider",
    "MiniSkydiveClient",
    "PhraseWakeWordAdapter",
    "SpeculativeCommand",
    "WakeWordHit",
    "WakeWordProvider",
    "detect_correction",
    "match_speculative_command",
]
