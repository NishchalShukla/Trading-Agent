import angel_auth
import time

_cached_session = None
_session_time = 0

def get_angel_session_cached():
    global _cached_session, _session_time
    now = time.time()
    # Cache for 50 minutes (Angel sessions usually last hours, but better safe)
    if _cached_session and (now - _session_time) < 3000:
        return _cached_session

    try:
        import pyotp
        from SmartApi import SmartConnect
        import config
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

angel_auth.get_angel_session = get_angel_session_cached
