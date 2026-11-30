from fastapi.testclient import TestClient

from tests.e2e_app import EMAIL, PASSWORD, create_test_app


def test_login_profile_protected_routes_and_logout_use_real_authentication():
    with TestClient(create_test_app()) as client:
        assert client.get("/api/v1/auth/me").status_code == 401
        assert client.get("/api/v1/jobs").status_code == 401
        assert client.post("/api/v1/auth/login", json={"email": EMAIL, "password": "wrong"}).status_code == 401
        response = client.post("/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD})
        assert response.status_code == 200
        headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
        profile = client.get("/api/v1/auth/me", headers=headers)
        assert profile.status_code == 200
        assert profile.json()["data"]["email"] == EMAIL
        assert profile.json()["data"]["auth_source"] == "password"
        assert profile.json()["data"]["editor_usage_agreement_accepted"] is False
        assert client.post(
            "/api/v1/users/me/editor-usage-agreement",
            headers=headers,
        ).status_code == 403
        assert client.get("/api/v1/auth/me", headers={"Authorization": "Bearer invalid"}).status_code == 401
        assert client.post("/api/v1/auth/logout", headers=headers).status_code == 200


def test_editor_usage_agreement_is_persisted_and_returned_by_profile():
    with TestClient(create_test_app(permission="Editor")) as client:
        response = client.post(
            "/api/v1/auth/login",
            json={"email": EMAIL, "password": PASSWORD},
        )
        headers = {"Authorization": f"Bearer {response.json()['access_token']}"}

        agreement = client.post(
            "/api/v1/users/me/editor-usage-agreement",
            headers=headers,
        )
        assert agreement.status_code == 200
        agreement_data = agreement.json()["data"]
        assert agreement_data["editor_usage_agreement_accepted"] is True
        assert agreement_data["editor_usage_agreement_accepted_at"]

        profile = client.get("/api/v1/auth/me", headers=headers)
        assert profile.status_code == 200
        assert profile.json()["data"]["editor_usage_agreement_accepted"] is True
        assert (
            profile.json()["data"]["editor_usage_agreement_accepted_at"]
            == agreement_data["editor_usage_agreement_accepted_at"]
        )


def test_invalid_credentials_reach_login_limit_instead_of_server_error():
    with TestClient(create_test_app()) as client:
        for _ in range(5):
            assert client.post("/api/v1/auth/login", json={"email": EMAIL, "password": "wrong"}).status_code == 401
        response = client.post("/api/v1/auth/login", json={"email": EMAIL, "password": "wrong"})
        assert response.status_code == 429
        assert int(response.headers["Retry-After"]) > 0
        assert client.get("/api/v1/auth/me").status_code == 401
