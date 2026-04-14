from .base import BaseAgent
from models.signals import SentimentSignal


class SentimentAgent(BaseAgent):
    """
    Analyzes earnings call transcripts for tone, guidance direction,
    and management confidence signals.

    Reads the transcript text, identifies linguistic cues (hedging language,
    conviction in guidance, tone shifts vs prior quarters), and returns a
    structured SentimentSignal with management_confidence score and
    guidance_direction.

    TODO: Implement in Phase 3
    """

    async def analyze(self, ticker: str, transcript: str) -> SentimentSignal:
        """
        Analyze an earnings call transcript for a given ticker.

        Args:
            ticker: Stock ticker symbol
            transcript: Full earnings call transcript text

        Returns:
            SentimentSignal with tone, management_confidence, and guidance_direction

        Raises:
            NotImplementedError: Until Phase 3 implementation
        """
        raise NotImplementedError("SentimentAgent not yet implemented")
