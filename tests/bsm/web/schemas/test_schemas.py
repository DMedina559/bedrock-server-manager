import hashlib
import json
from importlib.resources import files

import pytest
from pydantic import TypeAdapter, ValidationError

from bedrock_server_manager.models.common import NewPassword
from bedrock_server_manager.web.schemas.addon import (
    AddonActionItem,
    AddonBatchActionPayload,
    AddonInstallPayload,
)
from bedrock_server_manager.web.schemas.server import (
    AddPlayersPayload,
    CommandPayload,
    PlayerPayload,
)
from bedrock_server_manager.web.schemas.users import (
    ChangePasswordPayload,
    ProfileUpdatePayload,
)


def test_command_payload_validation():
    """Test CommandPayload validates correctly."""
    # Valid
    payload = CommandPayload(command="stop")
    assert payload.command == "stop"

    # Invalid: empty command
    with pytest.raises(ValidationError):
        CommandPayload(command="")


def test_add_players_payload_validation():
    """Test AddPlayersPayload validates correctly."""
    # Valid
    payload = AddPlayersPayload(players=[PlayerPayload(name="Gamer", xuid="123")])
    assert payload.players == [PlayerPayload(name="Gamer", xuid="123")]

    # Invalid: legacy string list, empty list, duplicate XUIDs, non-uint64 XUIDs
    with pytest.raises(ValidationError):
        AddPlayersPayload(players=["Gamer:123"])
    with pytest.raises(ValidationError):
        AddPlayersPayload(players=[])
    with pytest.raises(ValidationError):
        AddPlayersPayload(
            players=[
                PlayerPayload(name="Gamer", xuid="123"),
                PlayerPayload(name="Other", xuid="123"),
            ]
        )
    for bad_xuid in ("abc", "-1", "18446744073709551616", "123 456", ""):
        with pytest.raises(ValidationError):
            PlayerPayload(name="Gamer", xuid=bad_xuid)
    assert (
        PlayerPayload(name="MaxUint64", xuid="18446744073709551615").xuid
        == "18446744073709551615"
    )


def test_addon_action_payload_validation():
    """Test batch addon payloads validate correctly."""
    # Valid
    payload = AddonBatchActionPayload(
        addons=[AddonActionItem(pack_uuid="123", pack_type="behavior")]
    )
    assert payload.addons[0].pack_uuid == "123"
    assert payload.stop_start_server is False
    assert payload.restart_only_on_success is True

    install = AddonInstallPayload(files=["demo.mcpack"])
    assert install.files == ["demo.mcpack"]
    assert install.stop_start_server is False

    # Invalid: missing fields, empty list, duplicates
    with pytest.raises(ValidationError):
        AddonActionItem(pack_uuid="123")
    with pytest.raises(ValidationError):
        AddonBatchActionPayload(addons=[])
    with pytest.raises(ValidationError):
        AddonBatchActionPayload(
            addons=[
                AddonActionItem(pack_uuid="123", pack_type="behavior"),
                AddonActionItem(pack_uuid="123", pack_type="behavior"),
            ]
        )
    with pytest.raises(ValidationError):
        AddonInstallPayload(files=[])
    with pytest.raises(ValidationError):
        AddonInstallPayload(files=["demo.mcpack", "DEMO.mcpack"])


def test_profile_update_payload_validation():
    """Test ProfileUpdatePayload validates properly."""
    # Valid full update
    payload = ProfileUpdatePayload(
        email="test@test.com",
        full_name="Test User",
    )
    assert payload.full_name == "Test User"
    assert payload.email == "test@test.com"

    # Invalid partial update (both required)
    with pytest.raises(ValidationError):
        ProfileUpdatePayload(full_name="Test User")


def test_change_password_payload_validation():
    payload = ChangePasswordPayload(
        current_password="old", new_password="new sufficient passphrase"
    )
    assert payload.current_password.get_secret_value() == "old"
    assert payload.new_password.get_secret_value() == "new sufficient passphrase"

    with pytest.raises(ValidationError):
        ChangePasswordPayload(current_password="old")


@pytest.mark.parametrize("password", ["", "x" * 1025, "é" * 513])
def test_password_constraints_are_shared(password):
    from bedrock_server_manager.web.schemas.auth import UserLoginPayload

    with pytest.raises(ValidationError):
        ChangePasswordPayload(current_password="old", new_password=password)
    with pytest.raises(ValidationError):
        UserLoginPayload(username="user", password=password)


def test_password_payloads_mask_secrets():
    payload = ChangePasswordPayload(
        current_password="sample-current", new_password="sample-new secret passphrase"
    )
    assert "sample-current" not in repr(payload)
    assert "sample-new secret passphrase" not in payload.model_dump_json()


@pytest.mark.parametrize(
    "model,data",
    [
        ("UpdateUserRolePayload", {"role": "superadmin"}),
        ("UpdateUserRolePayload", {"role": "user", "typo": True}),
        ("GenerateTokenPayload", {"role": "owner"}),
        ("PluginStatusSetPayload", {"enabled": "true"}),
        ("PropertiesPayload", {"properties": {"max-players": 10}}),
        ("ServerSettingItemPayload", {"key": "custom.a", "value": float("nan")}),
    ],
)
def test_http_inputs_reject_invalid_data(model, data):
    from bedrock_server_manager.web import schemas

    with pytest.raises(ValidationError):
        getattr(schemas, model).model_validate(data)


def test_packaged_password_list_has_provenance_and_preserves_eight_character_policy():
    directory = files("bedrock_server_manager").joinpath("data")
    data = directory.joinpath("common-passwords.txt").read_bytes()
    metadata = json.loads(
        directory.joinpath("common-passwords-source.json").read_text()
    )
    assert hashlib.sha256(data).hexdigest() == metadata["sha256"]
    assert len(data.splitlines()) == metadata["entries"] >= 1000
    assert "MIT License" in directory.joinpath("common-passwords.LICENSE").read_text()
    assert (
        TypeAdapter(NewPassword).validate_python("Otter42!").get_secret_value()
        == "Otter42!"
    )
    for password in ["short42", "PaSsWoRd", "12345678", "iloveyou"]:
        with pytest.raises(ValidationError):
            TypeAdapter(NewPassword).validate_python(password)
