import pytest


async def test_server_dependency_accepts_actual_installation(
    admin_auth_client, real_bedrock_server
):
    response = await admin_auth_client.get(
        f"/api/v1/server/{real_bedrock_server.server_name}/properties/get"
    )
    assert response.status_code == 200
    assert "properties" in response.json()


@pytest.mark.parametrize(
    ("name", "expected_status"),
    [("missing_server", 404), ("missing@server", 400)],
)
async def test_server_dependency_rejects_missing_or_invalid_names(
    admin_auth_client, name, expected_status
):
    response = await admin_auth_client.get(f"/api/v1/server/{name}/properties/get")
    assert response.status_code == expected_status
    assert "error" in response.json()
