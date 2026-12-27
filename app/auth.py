"""Проверка подписи Telegram: без неё любой мог бы назваться чужим ID или админом."""
import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl


def check_init_data(raw: str, token: str, max_age: int = 86400):
    """Возвращает пользователя Telegram или None."""
    try:
        data = dict(parse_qsl(raw, keep_blank_values=True, strict_parsing=True))
        got = data.pop("hash")
        text = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
        secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
        want = hmac.new(secret, text.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(want.encode(), got.encode()):
            return None
        if time.time() - int(data["auth_date"]) > max_age:
            return None
        user = json.loads(data["user"])
        return user if isinstance(user.get("id"), int) else None
    except (ValueError, KeyError, AttributeError):
        return None
