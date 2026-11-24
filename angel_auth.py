"""
angel_auth.py
Handles login and session management for Angel One SmartAPI.
Uses pyotp TOTP for automatic 2FA login without manual OTP entry,
and caches the authenticated session for 2 hours.
"""

import logging
import time

import pyotp

import config

logger = logging.getLogger(__name__)

_cached_session = None
_session_time = 0.0
SESSION_TTL_SECONDS = 7200  # 2 hours


def get_angel_session():
    """
    Log into Angel One SmartAPI using TOTP auto-generation.
    Imports SmartConnect lazily so offline imports/tests have zero network side effects.
    """
    global _cached_session, _session_time
    now = time.time()

    if _cached_session and (now - _session_time) < SESSION_TTL_SECONDS:
        return _cached_session

    try:
        from SmartApi import SmartConnect

        totp = pyotp.TOTP(config.ANGEL_TOTP_SECRET).now()
        smart_api = SmartConnect(api_key=config.ANGEL_API_KEY)

        session_data = smart_api.generateSession(
            config.ANGEL_CLIENT_ID,
            config.ANGEL_MPIN,
            totp,
        )

        if session_data.get("status") is False:
            raise RuntimeError(f"Login failed: {session_data.get('message')}")

        smart_api.my_refresh_token = session_data["data"]["refreshToken"]
        _cached_session = smart_api
        _session_time = now
        return smart_api

    except Exception as exc:
        logger.error("Angel One login error: %s", exc)
        return None


def test_connection():
    """Quick connectivity check — run `python angel_auth.py` directly."""
    smart_api = get_angel_session()
    if smart_api:
        profile = smart_api.getProfile(smart_api.my_refresh_token)
        client_name = profile.get("data", {}).get("name", "Unknown")
        print(f"Connected successfully — Client: {client_name}")
        return True

    print("Connection failed — verify credentials in .env")
    return False


if __name__ == "__main__":
    test_connection()
