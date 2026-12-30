from pathlib import Path

import pytest

from bedrock_server_manager.api.properties import (
    get_properties,
    set_properties,
    validate_property_value,
)
from bedrock_server_manager.error import UserInputError
from bedrock_server_manager.models import (
    GetPropertiesRequest,
    SetPropertiesRequest,
    ValidatePropertyValueRequest,
)


async def test_property_api_updates_and_validates_before_writing(
    app_context, real_bedrock_server
):
    name = real_bedrock_server.server_name
    path = Path(real_bedrock_server.paths.server_dir) / "server.properties"
    original = path.read_bytes()

    with pytest.raises(UserInputError):
        await set_properties(
            SetPropertiesRequest(
                server_name=name,
                properties_to_update={"server-port": "0"},
            ),
            app_context=app_context,
        )
    assert path.read_bytes() == original

    result = await set_properties(
        SetPropertiesRequest(
            server_name=name,
            properties_to_update={"server-name": "API Server", "max-players": "30"},
        ),
        app_context=app_context,
    )
    assert result.status == "success"
    properties = await get_properties(
        GetPropertiesRequest(server_name=name), app_context=app_context
    )
    assert properties.properties["server-name"] == "API Server"
    assert "server-name=API Server" in properties.raw_content


@pytest.mark.parametrize(
    ("prop", "val"),
    [
        ("server-port", "19132"),
        ("server-name", "Hello"),
        ("enable-packet-rate-limiter", "true"),
        ("enable-packet-rate-limiter", "false"),
        ("server-authoritative-block-breaking", "true"),
        ("server-authoritative-entity-attack-request-validation", "disabled"),
        ("server-authoritative-entity-attack-request-validation", "observe"),
        ("server-authoritative-entity-attack-request-validation", "enforce"),
        ("server-authoritative-entity-attack-range-validation", "enforce"),
        ("server-authoritative-entity-attack-range-tolerance", "0"),
        ("server-authoritative-entity-attack-range-tolerance", "0.5"),
        ("player-movement-action-direction-threshold", "-1.0"),
        ("player-movement-action-direction-threshold", "-0.25"),
        ("player-movement-action-direction-threshold", "0.85"),
        ("server-authoritative-block-breaking-pick-range-scalar", "1.5"),
        ("persistent-ticking-area-max-count", "10"),
        ("persistent-ticking-area-max-count", "unlimited"),
        ("persistent-ticking-area-max-chunks", "100"),
        ("transient-ticking-area-max-chunks", "2147483647"),
        ("server-ip", ""),
        ("server-ip", "0.0.0.0"),
        ("server-ip", "::"),
        ("server-ip", "[::1]"),
        ("server-public-ip", ""),
        ("server-public-ip", "203.0.113.10"),
        ("server-public-ip", "2001:db8::1"),
        ("server-public-ip", "[2001:db8::1]"),
        ("server-performance-warning-threshold-ms", "-1"),
        ("server-performance-warning-threshold-ms", "0"),
        ("server-performance-warning-threshold-ms", "125"),
        ("server-performance-warning-cooldown-minutes", "0"),
        ("server-performance-warning-cooldown-minutes", "2"),
        ("server-udp-ports", ""),
        ("server-udp-ports", "19489"),
        ("server-udp-ports", "29489:19489"),
        ("server-udp-ports", "19400-19500"),
        ("server-udp-ports", "21200-21300:19400-19500"),
    ],
)
def test_validate_property_value_accepts_valid_inputs(prop, val):
    result = validate_property_value(
        request=ValidatePropertyValueRequest(property_name=prop, value=val)
    )
    assert result.status == "success"
    assert result.valid is True


@pytest.mark.parametrize(
    ("prop", "val"),
    [
        ("server-name", "Bad;Name"),
        ("level-name", "Bad@Name"),
        ("server-name", "A" * 101),
        ("level-name", "B" * 81),
        ("server-port", "0"),
        ("server-port", "65536"),
        ("server-portv6", "0"),
        ("server-portv6", "90000"),
        ("max-players", "0"),
        ("view-distance", "4"),
        ("tick-distance", "15"),
        ("tick-distance", "3"),
        ("enable-packet-rate-limiter", "yes"),
        ("server-authoritative-block-breaking", "1"),
        ("server-authoritative-entity-attack-request-validation", "strict"),
        ("server-authoritative-entity-attack-range-validation", "on"),
        ("server-authoritative-entity-attack-range-tolerance", "-0.1"),
        ("player-movement-action-direction-threshold", "-1.1"),
        ("player-movement-action-direction-threshold", "1.1"),
        ("server-authoritative-block-breaking-pick-range-scalar", "1.0"),
        ("server-authoritative-block-breaking-pick-range-scalar", "0.5"),
        ("persistent-ticking-area-max-count", "0"),
        ("persistent-ticking-area-max-count", "2147483648"),
        ("persistent-ticking-area-max-chunks", "-5"),
        ("transient-ticking-area-max-chunks", "lots"),
        ("server-ip", "not-an-ip"),
        ("server-ip", "[127.0.0.1]"),
        ("server-public-ip", "999.999.999.999"),
        ("server-performance-warning-threshold-ms", "fast"),
        ("server-performance-warning-cooldown-minutes", "-1"),
        ("server-udp-ports", "0"),
        ("server-udp-ports", "65536"),
        ("server-udp-ports", "19500-19400"),
        ("server-udp-ports", "21200-21205:19400-19410"),
        ("server-udp-ports", "19132:19133:19134"),
        ("server-udp-ports", "abc"),
    ],
)
def test_validate_property_value_rejects_invalid_inputs(prop, val):
    assert (
        validate_property_value(
            request=ValidatePropertyValueRequest(property_name=prop, value=val)
        ).valid
        is False
    )


@pytest.mark.parametrize(
    "name",
    [
        "player-position-acceptance-threshold",
        "server-authoritative-block-breaking-pick-range-scalar",
        "player-movement-action-direction-threshold",
        "server-authoritative-entity-attack-range-tolerance",
    ],
)
@pytest.mark.parametrize("value", ["nan", "inf", "-inf", "NaN"])
def test_validate_property_value_rejects_non_finite_numbers(name, value):
    assert not validate_property_value(
        ValidatePropertyValueRequest(property_name=name, value=value)
    ).valid
