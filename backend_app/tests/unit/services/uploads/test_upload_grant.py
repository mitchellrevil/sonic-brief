from unittest.mock import patch

import jwt
import pytest

from app.core.errors.domain import PermissionError
from app.services.uploads.upload_grant import UploadGrant


def grant_at(now=1000):
    with patch("app.services.uploads.upload_grant.time.time", return_value=now):
        return UploadGrant("test-secret").issue(
            owner="owner", blob_url="https://storage/recordings/direct/owner/clip.wav",
            filename="clip.wav", action_id="action",
        )


def test_grant_keeps_exact_path_and_fixed_deadline():
    token = grant_at()
    with patch("app.services.uploads.upload_grant.time.time", return_value=2000):
        claim = UploadGrant("test-secret").verify(token, owner="owner", action_id="action")
    assert claim["expires"] == 1000 + 12 * 3600
    assert claim["blob_url"] == "https://storage/recordings/direct/owner/clip.wav"


@pytest.mark.parametrize("owner,action", [("other", "action"), ("owner", "other")])
def test_grant_rejects_different_owner_or_action(owner, action):
    with patch("app.services.uploads.upload_grant.time.time", return_value=2000):
        with pytest.raises(PermissionError):
            UploadGrant("test-secret").verify(grant_at(), owner=owner, action_id=action)


def test_grant_rejects_tampering_and_expiry():
    token = grant_at()
    with pytest.raises(PermissionError):
        UploadGrant("test-secret").verify("a" + token[1:], owner="owner", action_id="action")
    with patch("app.services.uploads.upload_grant.time.time", return_value=1000 + 12 * 3600):
        with pytest.raises(PermissionError):
            UploadGrant("test-secret").verify(token, owner="owner", action_id="action")


def test_grant_cannot_authenticate_as_application_jwt():
    with pytest.raises(jwt.InvalidTokenError):
        jwt.decode(grant_at(), "test-secret", algorithms=["HS256"])


def test_derived_key_cannot_sign_an_application_access_token():
    derived = UploadGrant("test-secret").key
    token = jwt.encode({"sub": "owner", "exp": 9999999999}, derived, algorithm="HS256")
    with pytest.raises(jwt.InvalidSignatureError):
        jwt.decode(token, "test-secret", algorithms=["HS256"])
