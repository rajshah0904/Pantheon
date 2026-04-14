"""
C++ execution core.
Will contain:
- Order book (bids/asks, matching engine)
- Position tracker with real-time Greeks
- Risk enforcement layer
- ZeroMQ bridge to Python strategy layer

C++ development begins in Phase 2.
Python interfaces defined here so strategy layer
can be written against them before C++ is built.
"""


class OrderBook:
    """
    Interface for C++ order book.
    TODO: Implement via pybind11 in Phase 2
    """
    pass


class PositionTracker:
    """
    Interface for C++ position tracker.
    TODO: Implement via pybind11 in Phase 2
    """
    pass
