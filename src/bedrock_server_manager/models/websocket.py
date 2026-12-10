"""Serializable websocket API request and response contracts."""

from pydantic import Field, JsonValue

from .common import ActionResponse, APIRequest, DeliveryResult, NonEmptyStr


class BroadcastRequest(APIRequest):
    topic: NonEmptyStr
    data: JsonValue


class BroadcastResponse(ActionResponse):
    delivery: DeliveryResult = Field(default_factory=DeliveryResult)


class SendToUserRequest(APIRequest):
    username: NonEmptyStr
    data: JsonValue


class SendToUserResponse(ActionResponse):
    delivery: DeliveryResult = Field(default_factory=DeliveryResult)


class SendToClientRequest(APIRequest):
    client_id: NonEmptyStr
    data: JsonValue


class SendToClientResponse(ActionResponse):
    delivery: DeliveryResult = Field(default_factory=DeliveryResult)


class PublishWsEventRequest(APIRequest):
    event_name: NonEmptyStr
    data: JsonValue


class PublishWsEventResponse(ActionResponse):
    delivery: DeliveryResult = Field(default_factory=DeliveryResult)
