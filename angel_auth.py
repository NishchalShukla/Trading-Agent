"""
angel_auth.py
Handles login and session management for Angel One SmartAPI.
Uses TOTP for automatic 2FA login - no manual OTP entry needed.
"""

import pyotp
from SmartApi import SmartConnect
import config


_cached_session = None
_session_time = 0

def get_angel_session():
    """
    Logs into Angel One SmartAPI using TOTP auto-generation.
    Returns an authenticated SmartConnect object you can use for all API calls.
    """
    global _cached_session, _session_time
    import time
    now = time.time()
    
    # Cache session for 2 hours
    if _cached_session and (now - _session_time) < 7200:
        return _cached_session

    try:
        totp = pyotp.TOTP(config.ANGEL_TOTP_SECRET).now()

        smart_api = SmartConnect(api_key=config.ANGEL_API_KEY)

        session_data = smart_api.generateSession(
            config.ANGEL_CLIENT_ID,
            config.ANGEL_MPIN,
            totp
        )

        if session_data.get("status") is False:
            raise Exception(f"Login failed: {session_data.get('message')}")

        smart_api.my_refresh_token = session_data["data"]["refreshToken"]
        
        _cached_session = smart_api
        _session_time = now
        
        return smart_api

    except Exception as e:
        print(f"Angel One login error: {e}")
        return None


def test_connection():
    """Quick test to confirm login works. Run this file directly to test."""
    smart_api = get_angel_session()

    if smart_api:
        profile = smart_api.getProfile(smart_api.my_refresh_token)

        print("Connected successfully")
        print(f"Client: {profile.get('data', {}).get('name', 'Unknown')}")
        return True
    else:
        print("Connection failed - check your config.py credentials")
        return False


if __name__ == "__main__":
    test_connection()
