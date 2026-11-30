"""Bounded, owner-bound permission to renew one server-selected upload."""

import base64
import hashlib
import hmac
import json
import time
from typing import Any

from ...core.errors.domain import PermissionError

UPLOAD_SESSION_SECONDS = 12 * 60 * 60


class UploadGrant:
    def __init__(self, secret: str):
        # Separate this capability from application access/refresh JWTs.
        self.key = hmac.digest(secret.encode(), b"sonic-upload-renewal-v1", "sha256")

    def issue(self, *, owner: str, blob_url: str, filename: str, action_id: str) -> str:
        payload = json.dumps({
            "owner": owner, "blob_url": blob_url, "filename": filename,
            "action_id": action_id, "expires": int(time.time()) + UPLOAD_SESSION_SECONDS,
        }, sort_keys=True, separators=(",", ":")).encode()
        encoded = base64.urlsafe_b64encode(payload).decode().rstrip("=")
        signature = hmac.new(self.key, encoded.encode(), hashlib.sha256).hexdigest()
        return f"{encoded}.{signature}"

    def verify(self, token: str, *, owner: str, action_id: str) -> dict[str, Any]:
        try:
            encoded, signature = token.split(".")
            expected = hmac.new(self.key, encoded.encode(), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(signature, expected):
                raise ValueError("signature")
            payload = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
            if (payload["owner"] != owner or payload["action_id"] != action_id
                    or payload["expires"] <= time.time()):
                raise ValueError("scope or expiry")
            return payload
        except (ValueError, TypeError, KeyError, UnicodeError) as exc:
            raise PermissionError("Upload authorisation expired or is invalid. Your recording is still available to retry.") from exc
