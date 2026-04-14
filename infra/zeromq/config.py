"""
ZeroMQ configuration for the C++ <-> Python bridge.

The C++ execution core publishes position updates and risk metrics on
PUB sockets. The Python strategy layer subscribes and sends order
requests back via PUSH/PULL.

Socket topology:
  C++ Publisher  ->  tcp://*:5555   (position updates, risk snapshots)
  Python Sub     ->  tcp://localhost:5555
  Python PUSH    ->  tcp://*:5556   (order requests to C++)
  C++ PULL       ->  tcp://localhost:5556

TODO: C++ layer implementation begins in Phase 2
"""

# C++ -> Python: position and risk data feed
POSITION_FEED_HOST = "localhost"
POSITION_FEED_PORT = 5555
POSITION_FEED_ADDR = f"tcp://{POSITION_FEED_HOST}:{POSITION_FEED_PORT}"

# Python -> C++: order submission channel
ORDER_CHANNEL_HOST = "localhost"
ORDER_CHANNEL_PORT = 5556
ORDER_CHANNEL_ADDR = f"tcp://{ORDER_CHANNEL_HOST}:{ORDER_CHANNEL_PORT}"

# Message topic prefixes for PUB/SUB filtering
TOPIC_POSITION_UPDATE = b"POSITION"
TOPIC_RISK_SNAPSHOT = b"RISK"
TOPIC_ORDER_FILL = b"FILL"

# Heartbeat interval in milliseconds
HEARTBEAT_INTERVAL_MS = 1000
