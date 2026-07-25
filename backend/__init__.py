"""Local control of Yeelight WiFi smart LEDs.

Implements the discovery and control protocol described in
docs/Yeelight_Inter-Operation_Spec.pdf.
"""

from .bulb import Bulb, YeelightError, listen_many
from .discovery import DeviceInfo, discover, listen_advertisements

__all__ = [
    "Bulb",
    "YeelightError",
    "listen_many",
    "DeviceInfo",
    "discover",
    "listen_advertisements",
]
