from typing import Any, Dict
import jwt
from app.core.config import AppConfig

class TokenDecodeError(Exception):
    pass

def decode_token(token: str, config: AppConfig) -> Dict[str, Any]:
    """Decode token and return payload. Raises TokenDecodeError on failure."""
    try:
        return jwt.decode(token, config.jwt_secret_key, algorithms=[config.jwt_algorithm])
    except jwt.InvalidTokenError as e:
        raise TokenDecodeError(str(e)) from e
