# Plugin contract models

Schemas are listed once. Local `$defs` references identify other models on this page; assemble them under `$defs` when using a schema validator.

## APIErrorResponse

```json
{
  "additionalProperties": false,
  "description": "Safe serialized failure; Python callers receive exceptions.",
  "properties": {
    "code": {
      "enum": [
        "validation_error",
        "not_found",
        "conflict",
        "forbidden",
        "unauthorized",
        "http_error",
        "operation_canceled",
        "invalid_server_name",
        "server_start_failed",
        "server_stop_failed",
        "server_error",
        "application_error",
        "internal_error",
        "unavailable",
        "operation_incomplete",
        "file_error",
        "storage_error",
        "configuration_error",
        "network_error",
        "system_error"
      ],
      "title": "Code",
      "type": "string"
    },
    "details": {
      "additionalProperties": {
        "$ref": "#/$defs/JsonValue"
      },
      "title": "Details",
      "type": "object"
    },
    "message": {
      "title": "Message",
      "type": "string"
    }
  },
  "required": [
    "code",
    "message"
  ],
  "title": "APIErrorResponse",
  "type": "object"
}
```

## AddGlobalBanRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "actor_user_id": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Actor User Id"
    },
    "actor_username": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Actor Username"
    },
    "players": {
      "description": "List of players to ban.",
      "items": {
        "$ref": "#/$defs/BanPlayerPayload"
      },
      "minItems": 1,
      "title": "Players",
      "type": "array"
    }
  },
  "required": [
    "players"
  ],
  "title": "AddGlobalBanRequest",
  "type": "object"
}
```

## AddGlobalBanResponse

```json
{
  "additionalProperties": false,
  "description": "Batch response for adding or updating global bans.",
  "properties": {
    "applied": {
      "items": {
        "type": "string"
      },
      "title": "Applied",
      "type": "array"
    },
    "failed": {
      "additionalProperties": {
        "$ref": "#/$defs/FailureInfo"
      },
      "title": "Failed",
      "type": "object"
    },
    "message": {
      "title": "Message",
      "type": "string"
    },
    "skipped": {
      "items": {
        "type": "string"
      },
      "title": "Skipped",
      "type": "array"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "partial",
        "skipped",
        "failed"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message"
  ],
  "title": "AddGlobalBanResponse",
  "type": "object"
}
```

## AddPlayerWarningRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "actor_user_id": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Actor User Id"
    },
    "actor_username": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Actor Username"
    },
    "player_id": {
      "minimum": 1,
      "title": "Player Id",
      "type": "integer"
    },
    "reason": {
      "maxLength": 500,
      "minLength": 1,
      "title": "Reason",
      "type": "string"
    },
    "server_name": {
      "anyOf": [
        {
          "examples": [
            "example"
          ],
          "minLength": 1,
          "pattern": "^[a-zA-Z0-9_-]+$",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Server Name"
    }
  },
  "required": [
    "reason",
    "player_id"
  ],
  "title": "AddPlayerWarningRequest",
  "type": "object"
}
```

## AddPlayerWarningResponse

```json
{
  "additionalProperties": false,
  "description": "Response model for issuing an administrative warning.",
  "properties": {
    "event": {
      "$ref": "#/$defs/PlayerModerationEventInfo"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "event"
  ],
  "title": "AddPlayerWarningResponse",
  "type": "object"
}
```

## AddPlayersManuallyRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "players": {
      "description": "List of players to add or update in the global player database.",
      "items": {
        "$ref": "#/$defs/PlayerPayload"
      },
      "minItems": 1,
      "title": "Players",
      "type": "array"
    }
  },
  "required": [
    "players"
  ],
  "title": "AddPlayersManuallyRequest",
  "type": "object"
}
```

## AddPlayersManuallyResponse

```json
{
  "additionalProperties": false,
  "description": "Batch response for adding or updating global players.",
  "properties": {
    "applied": {
      "items": {
        "type": "string"
      },
      "title": "Applied",
      "type": "array"
    },
    "failed": {
      "additionalProperties": {
        "$ref": "#/$defs/FailureInfo"
      },
      "title": "Failed",
      "type": "object"
    },
    "message": {
      "title": "Message",
      "type": "string"
    },
    "skipped": {
      "items": {
        "type": "string"
      },
      "title": "Skipped",
      "type": "array"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "partial",
        "skipped",
        "failed"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message"
  ],
  "title": "AddPlayersManuallyResponse",
  "type": "object"
}
```

## AddServerBanRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "actor_user_id": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Actor User Id"
    },
    "actor_username": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Actor Username"
    },
    "players": {
      "description": "List of players to ban.",
      "items": {
        "$ref": "#/$defs/BanPlayerPayload"
      },
      "minItems": 1,
      "title": "Players",
      "type": "array"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "players",
    "server_name"
  ],
  "title": "AddServerBanRequest",
  "type": "object"
}
```

## AddServerBanResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "applied": {
      "items": {
        "type": "string"
      },
      "title": "Applied",
      "type": "array"
    },
    "failed": {
      "additionalProperties": {
        "$ref": "#/$defs/FailureInfo"
      },
      "title": "Failed",
      "type": "object"
    },
    "message": {
      "title": "Message",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "skipped": {
      "items": {
        "type": "string"
      },
      "title": "Skipped",
      "type": "array"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "partial",
        "skipped",
        "failed"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "server_name"
  ],
  "title": "AddServerBanResponse",
  "type": "object"
}
```

## AddToAllowlistRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "players": {
      "description": "List of players to add to the allowlist.",
      "items": {
        "$ref": "#/$defs/AllowlistPlayerPayload"
      },
      "minItems": 1,
      "title": "Players",
      "type": "array"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "players",
    "server_name"
  ],
  "title": "AddToAllowlistRequest",
  "type": "object"
}
```

## AddToAllowlistResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "applied": {
      "items": {
        "type": "string"
      },
      "title": "Applied",
      "type": "array"
    },
    "failed": {
      "additionalProperties": {
        "$ref": "#/$defs/FailureInfo"
      },
      "title": "Failed",
      "type": "object"
    },
    "message": {
      "title": "Message",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "skipped": {
      "items": {
        "type": "string"
      },
      "title": "Skipped",
      "type": "array"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "partial",
        "skipped",
        "failed"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "server_name"
  ],
  "title": "AddToAllowlistResponse",
  "type": "object"
}
```

## AddonActionItem

```json
{
  "additionalProperties": false,
  "description": "Identifies one installed addon pack for a batch action.",
  "properties": {
    "pack_type": {
      "description": "The type of the pack: 'behavior' or 'resource'.",
      "enum": [
        "behavior",
        "resource"
      ],
      "title": "Pack Type",
      "type": "string"
    },
    "pack_uuid": {
      "description": "The UUID of the pack.",
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Pack Uuid",
      "type": "string"
    }
  },
  "required": [
    "pack_uuid",
    "pack_type"
  ],
  "title": "AddonActionItem",
  "type": "object"
}
```

## AllowlistPlayer

```json
{
  "additionalProperties": false,
  "properties": {
    "alias": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Alias"
    },
    "ignoresPlayerLimit": {
      "default": false,
      "title": "Ignoresplayerlimit",
      "type": "boolean"
    },
    "name": {
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Name",
      "type": "string"
    },
    "xuid": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Xuid"
    }
  },
  "required": [
    "name"
  ],
  "title": "AllowlistPlayer",
  "type": "object"
}
```

## AllowlistPlayerPayload

```json
{
  "additionalProperties": false,
  "description": "Single player entry for allowlist batch addition.",
  "properties": {
    "alias": {
      "anyOf": [
        {
          "maxLength": 80,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Alias"
    },
    "ignoresPlayerLimit": {
      "default": false,
      "title": "Ignoresplayerlimit",
      "type": "boolean"
    },
    "name": {
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Name",
      "type": "string"
    },
    "xuid": {
      "anyOf": [
        {
          "examples": [
            "2535412345678901"
          ],
          "maxLength": 20,
          "minLength": 1,
          "pattern": "^\\d{1,20}$",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Xuid"
    }
  },
  "required": [
    "name"
  ],
  "title": "AllowlistPlayerPayload",
  "type": "object"
}
```

## ApplyPlayerGroupRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "action": {
      "enum": [
        "allowlist_add",
        "allowlist_remove",
        "permissions_set",
        "permissions_remove",
        "ban_add",
        "ban_remove"
      ],
      "title": "Action",
      "type": "string"
    },
    "actor_user_id": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Actor User Id"
    },
    "actor_username": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Actor Username"
    },
    "duration_seconds": {
      "anyOf": [
        {
          "maximum": 315360000,
          "minimum": 60,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Duration Seconds"
    },
    "expires_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Expires At"
    },
    "group_id": {
      "minimum": 1,
      "title": "Group Id",
      "type": "integer"
    },
    "ignores_player_limit": {
      "default": false,
      "title": "Ignores Player Limit",
      "type": "boolean"
    },
    "permission": {
      "anyOf": [
        {
          "enum": [
            "visitor",
            "member",
            "operator"
          ],
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Permission"
    },
    "reason": {
      "anyOf": [
        {
          "maxLength": 255,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason"
    },
    "servers": {
      "items": {
        "examples": [
          "example"
        ],
        "minLength": 1,
        "pattern": "^[a-zA-Z0-9_-]+$",
        "type": "string"
      },
      "minItems": 1,
      "title": "Servers",
      "type": "array"
    }
  },
  "required": [
    "servers",
    "action",
    "group_id"
  ],
  "title": "ApplyPlayerGroupRequest",
  "type": "object"
}
```

## ApplyPlayerGroupResponse

```json
{
  "additionalProperties": false,
  "description": "Aggregate response for bulk-applying a player group across servers.",
  "properties": {
    "action": {
      "enum": [
        "allowlist_add",
        "allowlist_remove",
        "permissions_set",
        "permissions_remove",
        "ban_add",
        "ban_remove"
      ],
      "title": "Action",
      "type": "string"
    },
    "group_id": {
      "title": "Group Id",
      "type": "integer"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "results": {
      "items": {
        "$ref": "#/$defs/PlayerGroupApplyServerResult"
      },
      "title": "Results",
      "type": "array"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "group_id",
    "action"
  ],
  "title": "ApplyPlayerGroupResponse",
  "type": "object"
}
```

## BackupCopy

```json
{
  "additionalProperties": false,
  "properties": {
    "attempts": {
      "default": 0,
      "title": "Attempts",
      "type": "integer"
    },
    "completed_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Completed At"
    },
    "error": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Error"
    },
    "next_retry_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Next Retry At"
    },
    "status": {
      "enum": [
        "pending",
        "completed",
        "failed",
        "pruned"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "status"
  ],
  "title": "BackupCopy",
  "type": "object"
}
```

## BackupCreated

```json
{
  "additionalProperties": false,
  "description": "Compact creation receipt; inspect the archive for the full inventory.",
  "properties": {
    "backup_id": {
      "title": "Backup Id",
      "type": "string"
    },
    "components": {
      "items": {
        "enum": [
          "server_directory",
          "world",
          "server.properties",
          "allowlist.json",
          "permissions.json",
          "script_config",
          "bsm_settings",
          "behavior_packs",
          "resource_packs",
          "development_behavior_packs",
          "development_resource_packs"
        ],
        "type": "string"
      },
      "title": "Components",
      "type": "array"
    },
    "created_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Created At"
    },
    "encrypted": {
      "title": "Encrypted",
      "type": "boolean"
    },
    "file_count": {
      "title": "File Count",
      "type": "integer"
    },
    "filename": {
      "title": "Filename",
      "type": "string"
    },
    "size": {
      "title": "Size",
      "type": "integer"
    },
    "warnings": {
      "items": {
        "type": "string"
      },
      "title": "Warnings",
      "type": "array"
    }
  },
  "required": [
    "backup_id",
    "filename",
    "size",
    "encrypted",
    "components",
    "file_count"
  ],
  "title": "BackupCreated",
  "type": "object"
}
```

## BackupFile

```json
{
  "additionalProperties": false,
  "properties": {
    "component": {
      "enum": [
        "server_directory",
        "world",
        "server.properties",
        "allowlist.json",
        "permissions.json",
        "script_config",
        "bsm_settings",
        "behavior_packs",
        "resource_packs",
        "development_behavior_packs",
        "development_resource_packs"
      ],
      "title": "Component",
      "type": "string"
    },
    "executable": {
      "default": false,
      "title": "Executable",
      "type": "boolean"
    },
    "path": {
      "title": "Path",
      "type": "string"
    },
    "sha256": {
      "pattern": "^[a-f0-9]{64}$",
      "title": "Sha256",
      "type": "string"
    },
    "size": {
      "minimum": 0,
      "title": "Size",
      "type": "integer"
    }
  },
  "required": [
    "path",
    "size",
    "sha256",
    "component"
  ],
  "title": "BackupFile",
  "type": "object"
}
```

## BackupHealth

```json
{
  "additionalProperties": false,
  "properties": {
    "alerts": {
      "items": {
        "additionalProperties": {
          "$ref": "#/$defs/JsonValue"
        },
        "type": "object"
      },
      "title": "Alerts",
      "type": "array"
    },
    "count": {
      "title": "Count",
      "type": "integer"
    },
    "destination_failures": {
      "default": 0,
      "title": "Destination Failures",
      "type": "integer"
    },
    "destinations": {
      "additionalProperties": {
        "$ref": "#/$defs/JsonValue"
      },
      "title": "Destinations",
      "type": "object"
    },
    "drill": {
      "anyOf": [
        {
          "additionalProperties": {
            "$ref": "#/$defs/JsonValue"
          },
          "type": "object"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Drill"
    },
    "failed_count": {
      "default": 0,
      "title": "Failed Count",
      "type": "integer"
    },
    "last_error": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Error"
    },
    "last_failure_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Failure At"
    },
    "last_success_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Success At"
    },
    "last_verified_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Verified At"
    },
    "missing_key_ids": {
      "items": {
        "type": "string"
      },
      "title": "Missing Key Ids",
      "type": "array"
    },
    "older_key_ids": {
      "items": {
        "type": "string"
      },
      "title": "Older Key Ids",
      "type": "array"
    },
    "readiness": {
      "default": "unavailable",
      "enum": [
        "ready",
        "attention",
        "unavailable"
      ],
      "title": "Readiness",
      "type": "string"
    },
    "readiness_reasons": {
      "items": {
        "type": "string"
      },
      "title": "Readiness Reasons",
      "type": "array"
    },
    "recovery_backup_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Recovery Backup Id"
    },
    "schedule": {
      "anyOf": [
        {
          "additionalProperties": {
            "$ref": "#/$defs/JsonValue"
          },
          "type": "object"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Schedule"
    },
    "total_bytes": {
      "title": "Total Bytes",
      "type": "integer"
    },
    "unverified_count": {
      "default": 0,
      "title": "Unverified Count",
      "type": "integer"
    },
    "verification_interval_hours": {
      "title": "Verification Interval Hours",
      "type": "integer"
    }
  },
  "required": [
    "count",
    "total_bytes",
    "verification_interval_hours"
  ],
  "title": "BackupHealth",
  "type": "object"
}
```

## BackupHealthResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "health": {
      "$ref": "#/$defs/BackupHealth"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "health"
  ],
  "title": "BackupHealthResponse",
  "type": "object"
}
```

## BackupManifest

```json
{
  "additionalProperties": false,
  "properties": {
    "backup_id": {
      "format": "uuid",
      "title": "Backup Id",
      "type": "string"
    },
    "bedrock_version": {
      "title": "Bedrock Version",
      "type": "string"
    },
    "bsm_version": {
      "title": "Bsm Version",
      "type": "string"
    },
    "capture_finished_at": {
      "format": "date-time",
      "title": "Capture Finished At",
      "type": "string"
    },
    "capture_method": {
      "enum": [
        "offline",
        "live"
      ],
      "title": "Capture Method",
      "type": "string"
    },
    "capture_started_at": {
      "format": "date-time",
      "title": "Capture Started At",
      "type": "string"
    },
    "components": {
      "additionalProperties": {
        "enum": [
          "included",
          "absent"
        ],
        "type": "string"
      },
      "propertyNames": {
        "enum": [
          "server_directory",
          "world",
          "server.properties",
          "allowlist.json",
          "permissions.json",
          "script_config",
          "bsm_settings",
          "behavior_packs",
          "resource_packs",
          "development_behavior_packs",
          "development_resource_packs"
        ]
      },
      "title": "Components",
      "type": "object"
    },
    "created_at": {
      "format": "date-time",
      "title": "Created At",
      "type": "string"
    },
    "directories": {
      "items": {
        "type": "string"
      },
      "title": "Directories",
      "type": "array"
    },
    "files": {
      "items": {
        "$ref": "#/$defs/BackupFile"
      },
      "title": "Files",
      "type": "array"
    },
    "format": {
      "const": "bsmbackup",
      "default": "bsmbackup",
      "title": "Format",
      "type": "string"
    },
    "format_version": {
      "const": 1,
      "default": 1,
      "title": "Format Version",
      "type": "integer"
    },
    "mode": {
      "anyOf": [
        {
          "enum": [
            "world",
            "selected",
            "full"
          ],
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Mode"
    },
    "reason": {
      "default": "manual",
      "enum": [
        "manual",
        "pre_start",
        "pre_update",
        "pre_restore",
        "scheduled"
      ],
      "title": "Reason",
      "type": "string"
    },
    "selected_components": {
      "anyOf": [
        {
          "items": {
            "enum": [
              "server_directory",
              "world",
              "server.properties",
              "allowlist.json",
              "permissions.json",
              "script_config",
              "bsm_settings",
              "behavior_packs",
              "resource_packs",
              "development_behavior_packs",
              "development_resource_packs"
            ],
            "type": "string"
          },
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Selected Components"
    },
    "source_architecture": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Source Architecture"
    },
    "source_platform": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Source Platform"
    },
    "source_server": {
      "title": "Source Server",
      "type": "string"
    },
    "source_world": {
      "title": "Source World",
      "type": "string"
    },
    "warnings": {
      "items": {
        "type": "string"
      },
      "title": "Warnings",
      "type": "array"
    }
  },
  "required": [
    "backup_id",
    "created_at",
    "capture_started_at",
    "capture_finished_at",
    "bsm_version",
    "bedrock_version",
    "source_server",
    "source_world",
    "capture_method",
    "components",
    "files"
  ],
  "title": "BackupManifest",
  "type": "object"
}
```

## BackupSummary

```json
{
  "additionalProperties": false,
  "properties": {
    "backup_id": {
      "title": "Backup Id",
      "type": "string"
    },
    "copies": {
      "additionalProperties": {
        "$ref": "#/$defs/BackupCopy"
      },
      "title": "Copies",
      "type": "object"
    },
    "created_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Created At"
    },
    "drill": {
      "anyOf": [
        {
          "additionalProperties": {
            "$ref": "#/$defs/JsonValue"
          },
          "type": "object"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Drill"
    },
    "encrypted": {
      "title": "Encrypted",
      "type": "boolean"
    },
    "error": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Error"
    },
    "filename": {
      "title": "Filename",
      "type": "string"
    },
    "key_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Key Id"
    },
    "label": {
      "default": "",
      "title": "Label",
      "type": "string"
    },
    "manifest": {
      "anyOf": [
        {
          "$ref": "#/$defs/BackupManifest"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "notes": {
      "default": "",
      "title": "Notes",
      "type": "string"
    },
    "origin": {
      "default": "captured",
      "enum": [
        "captured",
        "imported"
      ],
      "title": "Origin",
      "type": "string"
    },
    "pinned": {
      "default": false,
      "title": "Pinned",
      "type": "boolean"
    },
    "protected_until": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Protected Until"
    },
    "purpose": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Purpose"
    },
    "size": {
      "title": "Size",
      "type": "integer"
    },
    "stage_durations_ms": {
      "additionalProperties": {
        "type": "number"
      },
      "title": "Stage Durations Ms",
      "type": "object"
    },
    "verification": {
      "$ref": "#/$defs/BackupVerification"
    }
  },
  "required": [
    "backup_id",
    "filename",
    "size",
    "encrypted"
  ],
  "title": "BackupSummary",
  "type": "object"
}
```

## BackupVerification

```json
{
  "additionalProperties": false,
  "properties": {
    "error": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Error"
    },
    "status": {
      "default": "unverified",
      "enum": [
        "unverified",
        "verified",
        "failed"
      ],
      "title": "Status",
      "type": "string"
    },
    "verified_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Verified At"
    }
  },
  "title": "BackupVerification",
  "type": "object"
}
```

## BackupsDiagnostics

```json
{
  "additionalProperties": false,
  "properties": {
    "archives": {
      "title": "Archives",
      "type": "integer"
    },
    "destination_failures": {
      "title": "Destination Failures",
      "type": "integer"
    },
    "failed": {
      "title": "Failed",
      "type": "integer"
    },
    "kind": {
      "const": "backups",
      "default": "backups",
      "title": "Kind",
      "type": "string"
    },
    "missing_keys": {
      "title": "Missing Keys",
      "type": "integer"
    },
    "servers": {
      "title": "Servers",
      "type": "integer"
    },
    "total_bytes": {
      "title": "Total Bytes",
      "type": "integer"
    },
    "without_backup": {
      "title": "Without Backup",
      "type": "integer"
    }
  },
  "required": [
    "servers",
    "archives",
    "total_bytes",
    "failed",
    "missing_keys",
    "destination_failures",
    "without_backup"
  ],
  "title": "BackupsDiagnostics",
  "type": "object"
}
```

## BanEnforcementStatus

```json
{
  "additionalProperties": false,
  "properties": {
    "available": {
      "title": "Available",
      "type": "boolean"
    },
    "error": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Error"
    }
  },
  "required": [
    "available"
  ],
  "title": "BanEnforcementStatus",
  "type": "object"
}
```

## BanInfo

```json
{
  "additionalProperties": false,
  "properties": {
    "alias": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Alias"
    },
    "banned_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Banned At"
    },
    "banned_by": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Banned By"
    },
    "expires_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Expires At"
    },
    "id": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Id"
    },
    "is_global": {
      "default": false,
      "title": "Is Global",
      "type": "boolean"
    },
    "player_name": {
      "title": "Player Name",
      "type": "string"
    },
    "reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason"
    },
    "server_name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Server Name"
    },
    "unban_schedule_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Unban Schedule Id"
    },
    "xuid": {
      "title": "Xuid",
      "type": "string"
    }
  },
  "required": [
    "player_name",
    "xuid"
  ],
  "title": "BanInfo",
  "type": "object"
}
```

## BanPlayerPayload

```json
{
  "additionalProperties": false,
  "description": "Single player entry for server or global ban batch addition.",
  "properties": {
    "duration_seconds": {
      "anyOf": [
        {
          "maximum": 315360000,
          "minimum": 60,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Duration Seconds"
    },
    "expires_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Expires At"
    },
    "name": {
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Name",
      "type": "string"
    },
    "reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason"
    },
    "xuid": {
      "examples": [
        "2535412345678901"
      ],
      "maxLength": 20,
      "minLength": 1,
      "pattern": "^\\d{1,20}$",
      "title": "Xuid",
      "type": "string"
    }
  },
  "required": [
    "xuid",
    "name"
  ],
  "title": "BanPlayerPayload",
  "type": "object"
}
```

## BroadcastRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "data": {
      "$ref": "#/$defs/JsonValue"
    },
    "topic": {
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Topic",
      "type": "string"
    }
  },
  "required": [
    "topic",
    "data"
  ],
  "title": "BroadcastRequest",
  "type": "object"
}
```

## BroadcastResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "delivery": {
      "$ref": "#/$defs/DeliveryResult"
    },
    "message": {
      "title": "Message",
      "type": "string"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "skipped",
        "partial"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message"
  ],
  "title": "BroadcastResponse",
  "type": "object"
}
```

## BucketPacketLimitParams

```json
{
  "description": "Parameters for Bedrock's ``BucketPacketLimitAlgorithm``.",
  "properties": {
    "drainRatePerSec": {
      "description": "Bucket drain rate per second in [0.0, 10000.0].",
      "maximum": 10000.0,
      "minimum": 0.0,
      "title": "Drainratepersec",
      "type": "number"
    },
    "maxBucketSize": {
      "description": "Maximum bucket size in [1, 10000].",
      "maximum": 10000,
      "minimum": 1,
      "title": "Maxbucketsize",
      "type": "integer"
    }
  },
  "required": [
    "drainRatePerSec",
    "maxBucketSize"
  ],
  "title": "BucketPacketLimitParams",
  "type": "object"
}
```

## CleanupResult

```json
{
  "additionalProperties": false,
  "properties": {
    "deleted": {
      "items": {
        "type": "string"
      },
      "title": "Deleted",
      "type": "array"
    },
    "failures": {
      "additionalProperties": {
        "$ref": "#/$defs/FailureInfo"
      },
      "title": "Failures",
      "type": "object"
    },
    "outcome": {
      "default": "noop",
      "enum": [
        "completed",
        "partial",
        "failed",
        "noop"
      ],
      "title": "Outcome",
      "type": "string"
    },
    "retained": {
      "items": {
        "type": "string"
      },
      "title": "Retained",
      "type": "array"
    }
  },
  "title": "CleanupResult",
  "type": "object"
}
```

## CollectionDiagnostics

```json
{
  "additionalProperties": false,
  "properties": {
    "active": {
      "default": false,
      "title": "Active",
      "type": "boolean"
    },
    "cache_age_seconds": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Cache Age Seconds"
    },
    "cache_hits": {
      "default": 0,
      "title": "Cache Hits",
      "type": "integer"
    },
    "collections": {
      "default": 0,
      "title": "Collections",
      "type": "integer"
    },
    "failures": {
      "default": 0,
      "title": "Failures",
      "type": "integer"
    },
    "last_duration_ms": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Duration Ms"
    },
    "last_error_type": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Error Type"
    },
    "last_periodic_error_type": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Periodic Error Type"
    },
    "last_periodic_success_at": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Periodic Success At"
    },
    "last_success_at": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Success At"
    },
    "periodic_cycles": {
      "default": 0,
      "title": "Periodic Cycles",
      "type": "integer"
    },
    "periodic_enabled": {
      "default": false,
      "title": "Periodic Enabled",
      "type": "boolean"
    },
    "periodic_failures": {
      "default": 0,
      "title": "Periodic Failures",
      "type": "integer"
    },
    "periodic_status": {
      "default": "disabled",
      "enum": [
        "disabled",
        "not_started",
        "running",
        "stopped",
        "failed"
      ],
      "title": "Periodic Status",
      "type": "string"
    },
    "requests": {
      "default": 0,
      "title": "Requests",
      "type": "integer"
    },
    "status": {
      "default": "ok",
      "enum": [
        "ok",
        "degraded",
        "unavailable"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "title": "CollectionDiagnostics",
  "type": "object"
}
```

## CompareDiagnosticSnapshotsRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "after": {
      "$ref": "#/$defs/DiagnosticSnapshot"
    },
    "before": {
      "$ref": "#/$defs/DiagnosticSnapshot"
    }
  },
  "required": [
    "before",
    "after"
  ],
  "title": "CompareDiagnosticSnapshotsRequest",
  "type": "object"
}
```

## CompareDiagnosticSnapshotsResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "after_snapshot_id": {
      "title": "After Snapshot Id",
      "type": "string"
    },
    "before_snapshot_id": {
      "title": "Before Snapshot Id",
      "type": "string"
    },
    "changes": {
      "items": {
        "$ref": "#/$defs/DiagnosticChange"
      },
      "maxItems": 200,
      "title": "Changes",
      "type": "array"
    },
    "elapsed_seconds": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "title": "Elapsed Seconds"
    },
    "same_instance": {
      "title": "Same Instance",
      "type": "boolean"
    },
    "truncated": {
      "default": false,
      "title": "Truncated",
      "type": "boolean"
    }
  },
  "required": [
    "before_snapshot_id",
    "after_snapshot_id",
    "same_instance",
    "elapsed_seconds"
  ],
  "title": "CompareDiagnosticSnapshotsResponse",
  "type": "object"
}
```

## ContentFileInfo

```json
{
  "additionalProperties": false,
  "description": "Metadata for a content library archive file.",
  "properties": {
    "filename": {
      "title": "Filename",
      "type": "string"
    },
    "modified_at": {
      "anyOf": [
        {
          "format": "date-time",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Modified At"
    },
    "size_bytes": {
      "minimum": 0,
      "title": "Size Bytes",
      "type": "integer"
    }
  },
  "required": [
    "filename",
    "size_bytes"
  ],
  "title": "ContentFileInfo",
  "type": "object"
}
```

## CreatePlayerGroupRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "color": {
      "anyOf": [
        {
          "pattern": "^#[0-9a-fA-F]{6}$",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Color"
    },
    "description": {
      "anyOf": [
        {
          "maxLength": 500,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Description"
    },
    "is_public": {
      "default": false,
      "title": "Is Public",
      "type": "boolean"
    },
    "name": {
      "maxLength": 80,
      "minLength": 1,
      "title": "Name",
      "type": "string"
    },
    "player_ids": {
      "items": {
        "minimum": 1,
        "type": "integer"
      },
      "title": "Player Ids",
      "type": "array"
    }
  },
  "required": [
    "name"
  ],
  "title": "CreatePlayerGroupRequest",
  "type": "object"
}
```

## CreatePlayerGroupResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "group": {
      "$ref": "#/$defs/PlayerGroupInfo"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "group"
  ],
  "title": "CreatePlayerGroupResponse",
  "type": "object"
}
```

## CreateSnapshotRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "components": {
      "anyOf": [
        {
          "items": {
            "enum": [
              "world",
              "server.properties",
              "allowlist.json",
              "permissions.json",
              "script_config",
              "bsm_settings",
              "behavior_packs",
              "resource_packs",
              "development_behavior_packs",
              "development_resource_packs"
            ],
            "type": "string"
          },
          "minItems": 1,
          "type": "array",
          "uniqueItems": true,
          "x-bsm-choice-labels": {
            "allowlist.json": "Allowlist",
            "behavior_packs": "Server behavior packs",
            "bsm_settings": "BSM server settings",
            "development_behavior_packs": "Development behavior packs",
            "development_resource_packs": "Development resource packs",
            "permissions.json": "Player permissions",
            "resource_packs": "Server resource packs",
            "script_config": "Script configuration",
            "server.properties": "Server properties",
            "world": "Active world (includes world packs)"
          },
          "x-bsm-default-components": [
            "world",
            "server.properties",
            "allowlist.json",
            "permissions.json",
            "script_config",
            "bsm_settings"
          ]
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Components"
    },
    "encrypted": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Encrypted"
    },
    "mode": {
      "anyOf": [
        {
          "enum": [
            "world",
            "selected",
            "full"
          ],
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Mode"
    },
    "purpose": {
      "default": "manual",
      "enum": [
        "manual",
        "scheduled",
        "pre_start",
        "pre_update"
      ],
      "title": "Purpose",
      "type": "string"
    },
    "schedule_slot": {
      "anyOf": [
        {
          "maxLength": 128,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Schedule Slot"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "stop_start_server": {
      "default": false,
      "title": "Stop Start Server",
      "type": "boolean"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "CreateSnapshotRequest",
  "type": "object"
}
```

## CreateSnapshotResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "backup": {
      "$ref": "#/$defs/BackupCreated"
    },
    "message": {
      "title": "Message",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "skipped",
        "partial"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "server_name",
    "backup"
  ],
  "title": "CreateSnapshotResponse",
  "type": "object"
}
```

## DatabaseStorageInfo

```json
{
  "additionalProperties": false,
  "description": "Database storage footprint and table row counts.",
  "properties": {
    "db_bytes": {
      "default": 0,
      "minimum": 0,
      "title": "Db Bytes",
      "type": "integer"
    },
    "dialect": {
      "default": "sqlite",
      "title": "Dialect",
      "type": "string"
    },
    "is_sqlite": {
      "default": true,
      "title": "Is Sqlite",
      "type": "boolean"
    },
    "shm_bytes": {
      "default": 0,
      "minimum": 0,
      "title": "Shm Bytes",
      "type": "integer"
    },
    "tables": {
      "items": {
        "$ref": "#/$defs/DatabaseTableStats"
      },
      "title": "Tables",
      "type": "array"
    },
    "total_bytes": {
      "default": 0,
      "minimum": 0,
      "title": "Total Bytes",
      "type": "integer"
    },
    "wal_bytes": {
      "default": 0,
      "minimum": 0,
      "title": "Wal Bytes",
      "type": "integer"
    }
  },
  "title": "DatabaseStorageInfo",
  "type": "object"
}
```

## DatabaseTableStats

```json
{
  "additionalProperties": false,
  "description": "Row count for a single database table.",
  "properties": {
    "row_count": {
      "minimum": 0,
      "title": "Row Count",
      "type": "integer"
    },
    "table_name": {
      "title": "Table Name",
      "type": "string"
    }
  },
  "required": [
    "table_name",
    "row_count"
  ],
  "title": "DatabaseTableStats",
  "type": "object"
}
```

## DeletePlayerCustomValueRequest

```json
{
  "additionalProperties": false,
  "description": "Delete a custom dot-path key from a player's plugin metadata.",
  "properties": {
    "key": {
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Key",
      "type": "string"
    },
    "player_id": {
      "minimum": 1,
      "title": "Player Id",
      "type": "integer"
    }
  },
  "required": [
    "player_id",
    "key"
  ],
  "title": "DeletePlayerCustomValueRequest",
  "type": "object"
}
```

## DeletePlayerCustomValueResponse

```json
{
  "additionalProperties": false,
  "description": "Response model for deleting a player custom key.",
  "properties": {
    "custom": {
      "additionalProperties": {
        "$ref": "#/$defs/JsonValue"
      },
      "title": "Custom",
      "type": "object"
    },
    "deleted": {
      "title": "Deleted",
      "type": "boolean"
    },
    "key": {
      "title": "Key",
      "type": "string"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "player_id": {
      "title": "Player Id",
      "type": "integer"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "player_id",
    "key",
    "deleted"
  ],
  "title": "DeletePlayerCustomValueResponse",
  "type": "object"
}
```

## DeletePlayerGroupRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "group_id": {
      "minimum": 1,
      "title": "Group Id",
      "type": "integer"
    }
  },
  "required": [
    "group_id"
  ],
  "title": "DeletePlayerGroupRequest",
  "type": "object"
}
```

## DeletePlayerGroupResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "group_id": {
      "title": "Group Id",
      "type": "integer"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "group_id"
  ],
  "title": "DeletePlayerGroupResponse",
  "type": "object"
}
```

## DeliveryResult

```json
{
  "additionalProperties": false,
  "description": "Immutable delivery outcome counts for transport and event observers.",
  "properties": {
    "failed": {
      "default": 0,
      "minimum": 0,
      "title": "Failed",
      "type": "integer"
    },
    "sent": {
      "default": 0,
      "minimum": 0,
      "title": "Sent",
      "type": "integer"
    },
    "targeted": {
      "default": 0,
      "minimum": 0,
      "title": "Targeted",
      "type": "integer"
    },
    "unavailable": {
      "default": 0,
      "minimum": 0,
      "title": "Unavailable",
      "type": "integer"
    }
  },
  "title": "DeliveryResult",
  "type": "object"
}
```

## DiagnosticChange

```json
{
  "additionalProperties": false,
  "properties": {
    "after": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "integer"
        },
        {
          "type": "boolean"
        },
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "After"
    },
    "before": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "integer"
        },
        {
          "type": "boolean"
        },
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Before"
    },
    "counter_reset": {
      "default": false,
      "title": "Counter Reset",
      "type": "boolean"
    },
    "delta": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Delta"
    },
    "field": {
      "title": "Field",
      "type": "string"
    },
    "subsystem": {
      "title": "Subsystem",
      "type": "string"
    }
  },
  "required": [
    "subsystem",
    "field",
    "before",
    "after"
  ],
  "title": "DiagnosticChange",
  "type": "object"
}
```

## DiagnosticEnvironment

```json
{
  "additionalProperties": false,
  "properties": {
    "backend_version": {
      "title": "Backend Version",
      "type": "string"
    },
    "database_dialect": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Database Dialect"
    },
    "database_schema_revision": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Database Schema Revision"
    },
    "frontend_version": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Frontend Version"
    },
    "operating_system": {
      "title": "Operating System",
      "type": "string"
    },
    "python_version": {
      "title": "Python Version",
      "type": "string"
    }
  },
  "required": [
    "backend_version",
    "python_version",
    "operating_system"
  ],
  "title": "DiagnosticEnvironment",
  "type": "object"
}
```

## DiagnosticFinding

```json
{
  "additionalProperties": false,
  "properties": {
    "issue": {
      "$ref": "#/$defs/DiagnosticIssue"
    },
    "owner": {
      "title": "Owner",
      "type": "string"
    },
    "subsystem": {
      "title": "Subsystem",
      "type": "string"
    }
  },
  "required": [
    "subsystem",
    "owner",
    "issue"
  ],
  "title": "DiagnosticFinding",
  "type": "object"
}
```

## DiagnosticHealthSample

```json
{
  "additionalProperties": false,
  "properties": {
    "ready": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "title": "Ready"
    },
    "sections": {
      "additionalProperties": {
        "enum": [
          "ok",
          "degraded",
          "unavailable",
          "unknown"
        ],
        "type": "string"
      },
      "maxProperties": 1000,
      "title": "Sections",
      "type": "object"
    },
    "status": {
      "enum": [
        "ok",
        "degraded",
        "unavailable",
        "unknown"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "status",
    "ready",
    "sections"
  ],
  "title": "DiagnosticHealthSample",
  "type": "object"
}
```

## DiagnosticHistory

```json
{
  "additionalProperties": false,
  "properties": {
    "available": {
      "title": "Available",
      "type": "boolean"
    },
    "next_cursor": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Next Cursor"
    },
    "records": {
      "items": {
        "$ref": "#/$defs/DiagnosticRecord"
      },
      "title": "Records",
      "type": "array"
    },
    "truncated": {
      "title": "Truncated",
      "type": "boolean"
    }
  },
  "required": [
    "records",
    "available",
    "truncated"
  ],
  "title": "DiagnosticHistory",
  "type": "object"
}
```

## DiagnosticIssue

```json
{
  "additionalProperties": false,
  "properties": {
    "action": {
      "anyOf": [
        {
          "enum": [
            "inspect_logs",
            "inspect_events",
            "inspect_storage",
            "inspect_plugins",
            "wait_for_drain",
            "check_configuration"
          ],
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Action"
    },
    "code": {
      "title": "Code",
      "type": "string"
    },
    "message": {
      "title": "Message",
      "type": "string"
    },
    "severity": {
      "default": "warning",
      "enum": [
        "warning",
        "error"
      ],
      "title": "Severity",
      "type": "string"
    }
  },
  "required": [
    "code",
    "message"
  ],
  "title": "DiagnosticIssue",
  "type": "object"
}
```

## DiagnosticRecord

```json
{
  "additionalProperties": false,
  "properties": {
    "backend_version": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Backend Version"
    },
    "code": {
      "maxLength": 80,
      "title": "Code",
      "type": "string"
    },
    "correlation_id": {
      "anyOf": [
        {
          "maxLength": 160,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Correlation Id"
    },
    "duration_ms": {
      "anyOf": [
        {
          "minimum": 0,
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Duration Ms"
    },
    "error_type": {
      "anyOf": [
        {
          "maxLength": 80,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Error Type"
    },
    "health": {
      "anyOf": [
        {
          "$ref": "#/$defs/DiagnosticHealthSample"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "id": {
      "title": "Id",
      "type": "string"
    },
    "instance_id": {
      "title": "Instance Id",
      "type": "string"
    },
    "operation": {
      "maxLength": 160,
      "title": "Operation",
      "type": "string"
    },
    "operation_id": {
      "anyOf": [
        {
          "maxLength": 160,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Operation Id"
    },
    "outcome": {
      "enum": [
        "completed",
        "failed",
        "cancelled"
      ],
      "title": "Outcome",
      "type": "string"
    },
    "owner": {
      "anyOf": [
        {
          "maxLength": 160,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Owner"
    },
    "phase": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Phase"
    },
    "subsystem": {
      "maxLength": 80,
      "pattern": "^[\\w.:-]+$",
      "title": "Subsystem",
      "type": "string"
    },
    "timestamp": {
      "title": "Timestamp",
      "type": "number"
    }
  },
  "required": [
    "id",
    "instance_id",
    "timestamp",
    "subsystem",
    "operation",
    "outcome",
    "code"
  ],
  "title": "DiagnosticRecord",
  "type": "object"
}
```

## DiagnosticRun

```json
{
  "additionalProperties": false,
  "properties": {
    "backend_version": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Backend Version"
    },
    "cancelled_records": {
      "title": "Cancelled Records",
      "type": "integer"
    },
    "current_instance": {
      "title": "Current Instance",
      "type": "boolean"
    },
    "failed_records": {
      "title": "Failed Records",
      "type": "integer"
    },
    "first_record_at": {
      "title": "First Record At",
      "type": "number"
    },
    "instance_id": {
      "title": "Instance Id",
      "type": "string"
    },
    "last_observed_phase": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Observed Phase"
    },
    "last_record_at": {
      "title": "Last Record At",
      "type": "number"
    },
    "recording_closed": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Recording Closed"
    },
    "retained_records": {
      "title": "Retained Records",
      "type": "integer"
    }
  },
  "required": [
    "instance_id",
    "first_record_at",
    "last_record_at",
    "retained_records",
    "failed_records",
    "cancelled_records",
    "current_instance"
  ],
  "title": "DiagnosticRun",
  "type": "object"
}
```

## DiagnosticRuns

```json
{
  "additionalProperties": false,
  "properties": {
    "available": {
      "title": "Available",
      "type": "boolean"
    },
    "runs": {
      "items": {
        "$ref": "#/$defs/DiagnosticRun"
      },
      "title": "Runs",
      "type": "array"
    },
    "truncated": {
      "title": "Truncated",
      "type": "boolean"
    }
  },
  "required": [
    "runs",
    "available",
    "truncated"
  ],
  "title": "DiagnosticRuns",
  "type": "object"
}
```

## DiagnosticSection

```json
{
  "additionalProperties": false,
  "properties": {
    "age_seconds": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Age Seconds"
    },
    "collected_at": {
      "title": "Collected At",
      "type": "number"
    },
    "data": {
      "anyOf": [
        {
          "discriminator": {
            "mapping": {
              "backups": "#/$defs/BackupsDiagnostics",
              "events": "#/$defs/EventsDiagnostics",
              "metrics": "#/$defs/MetricsDiagnostics",
              "plugin_values": "#/$defs/PluginValues",
              "plugins": "#/$defs/PluginsDiagnostics",
              "processes": "#/$defs/ProcessesDiagnostics",
              "runtime": "#/$defs/RuntimeDiagnostics",
              "state": "#/$defs/StateDiagnostics",
              "storage": "#/$defs/StorageDiagnostics",
              "tasks": "#/$defs/TasksDiagnostics",
              "transport": "#/$defs/TransportDiagnostics"
            },
            "propertyName": "kind"
          },
          "oneOf": [
            {
              "$ref": "#/$defs/RuntimeDiagnostics"
            },
            {
              "$ref": "#/$defs/StateDiagnostics"
            },
            {
              "$ref": "#/$defs/StorageDiagnostics"
            },
            {
              "$ref": "#/$defs/EventsDiagnostics"
            },
            {
              "$ref": "#/$defs/TransportDiagnostics"
            },
            {
              "$ref": "#/$defs/PluginsDiagnostics"
            },
            {
              "$ref": "#/$defs/TasksDiagnostics"
            },
            {
              "$ref": "#/$defs/ProcessesDiagnostics"
            },
            {
              "$ref": "#/$defs/MetricsDiagnostics"
            },
            {
              "$ref": "#/$defs/PluginValues"
            },
            {
              "$ref": "#/$defs/BackupsDiagnostics"
            }
          ]
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Data"
    },
    "duration_ms": {
      "default": 0,
      "title": "Duration Ms",
      "type": "number"
    },
    "issues": {
      "items": {
        "$ref": "#/$defs/DiagnosticIssue"
      },
      "maxItems": 20,
      "title": "Issues",
      "type": "array"
    },
    "last_success_at": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Success At"
    },
    "name": {
      "title": "Name",
      "type": "string"
    },
    "observed_at": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Observed At"
    },
    "owner": {
      "default": "application",
      "title": "Owner",
      "type": "string"
    },
    "stale": {
      "default": false,
      "title": "Stale",
      "type": "boolean"
    },
    "status": {
      "default": "unknown",
      "enum": [
        "ok",
        "degraded",
        "unavailable",
        "unknown"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "name",
    "collected_at"
  ],
  "title": "DiagnosticSection",
  "type": "object"
}
```

## DiagnosticSnapshot

```json
{
  "additionalProperties": false,
  "properties": {
    "collected_at": {
      "title": "Collected At",
      "type": "number"
    },
    "collection": {
      "$ref": "#/$defs/CollectionDiagnostics"
    },
    "counter_scope": {
      "const": "current_instance",
      "default": "current_instance",
      "title": "Counter Scope",
      "type": "string"
    },
    "environment": {
      "$ref": "#/$defs/DiagnosticEnvironment"
    },
    "instance_id": {
      "title": "Instance Id",
      "type": "string"
    },
    "persistence": {
      "$ref": "#/$defs/PersistenceDiagnostics"
    },
    "recent": {
      "anyOf": [
        {
          "$ref": "#/$defs/RecentDiagnosticWindow"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "registry": {
      "$ref": "#/$defs/RegistryDiagnostics"
    },
    "schema_version": {
      "const": 1,
      "default": 1,
      "title": "Schema Version",
      "type": "integer"
    },
    "sections": {
      "items": {
        "$ref": "#/$defs/DiagnosticSection"
      },
      "maxItems": 1000,
      "title": "Sections",
      "type": "array"
    },
    "snapshot_id": {
      "title": "Snapshot Id",
      "type": "string"
    },
    "summary": {
      "$ref": "#/$defs/DiagnosticSummary"
    }
  },
  "required": [
    "instance_id",
    "collected_at",
    "sections",
    "summary",
    "registry",
    "environment",
    "persistence"
  ],
  "title": "DiagnosticSnapshot",
  "type": "object"
}
```

## DiagnosticSummary

```json
{
  "additionalProperties": false,
  "properties": {
    "counts_by_status": {
      "additionalProperties": {
        "type": "integer"
      },
      "title": "Counts By Status",
      "type": "object"
    },
    "findings": {
      "items": {
        "$ref": "#/$defs/DiagnosticFinding"
      },
      "maxItems": 100,
      "title": "Findings",
      "type": "array"
    },
    "ready": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "title": "Ready"
    },
    "status": {
      "enum": [
        "ok",
        "degraded",
        "unavailable",
        "unknown"
      ],
      "title": "Status",
      "type": "string"
    },
    "truncated": {
      "default": false,
      "title": "Truncated",
      "type": "boolean"
    }
  },
  "required": [
    "status",
    "ready",
    "counts_by_status"
  ],
  "title": "DiagnosticSummary",
  "type": "object"
}
```

## DisableAddonRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "addons": {
      "description": "One or more addons to modify in a single batch.",
      "items": {
        "$ref": "#/$defs/AddonActionItem"
      },
      "minItems": 1,
      "title": "Addons",
      "type": "array"
    },
    "restart_only_on_success": {
      "default": true,
      "description": "Only restart the server after stopping if the operation succeeds.",
      "title": "Restart Only On Success",
      "type": "boolean"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "stop_start_server": {
      "default": false,
      "description": "Stop the server before applying addon changes and restart it afterward.",
      "title": "Stop Start Server",
      "type": "boolean"
    }
  },
  "required": [
    "addons",
    "server_name"
  ],
  "title": "DisableAddonRequest",
  "type": "object"
}
```

## DisableAddonResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "applied": {
      "items": {
        "type": "string"
      },
      "title": "Applied",
      "type": "array"
    },
    "failed": {
      "additionalProperties": {
        "$ref": "#/$defs/FailureInfo"
      },
      "title": "Failed",
      "type": "object"
    },
    "message": {
      "title": "Message",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "skipped": {
      "items": {
        "type": "string"
      },
      "title": "Skipped",
      "type": "array"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "partial",
        "skipped",
        "failed"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "server_name"
  ],
  "title": "DisableAddonResponse",
  "type": "object"
}
```

## DiskUsageInfo

```json
{
  "additionalProperties": false,
  "description": "Host filesystem free and total capacity for a storage volume.",
  "properties": {
    "free_bytes": {
      "minimum": 0,
      "title": "Free Bytes",
      "type": "integer"
    },
    "label": {
      "title": "Label",
      "type": "string"
    },
    "total_bytes": {
      "minimum": 0,
      "title": "Total Bytes",
      "type": "integer"
    },
    "used_bytes": {
      "minimum": 0,
      "title": "Used Bytes",
      "type": "integer"
    },
    "used_percent": {
      "maximum": 100,
      "minimum": 0,
      "title": "Used Percent",
      "type": "number"
    }
  },
  "required": [
    "label",
    "total_bytes",
    "used_bytes",
    "free_bytes",
    "used_percent"
  ],
  "title": "DiskUsageInfo",
  "type": "object"
}
```

## EnableAddonRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "addons": {
      "description": "One or more addons to modify in a single batch.",
      "items": {
        "$ref": "#/$defs/AddonActionItem"
      },
      "minItems": 1,
      "title": "Addons",
      "type": "array"
    },
    "restart_only_on_success": {
      "default": true,
      "description": "Only restart the server after stopping if the operation succeeds.",
      "title": "Restart Only On Success",
      "type": "boolean"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "stop_start_server": {
      "default": false,
      "description": "Stop the server before applying addon changes and restart it afterward.",
      "title": "Stop Start Server",
      "type": "boolean"
    }
  },
  "required": [
    "addons",
    "server_name"
  ],
  "title": "EnableAddonRequest",
  "type": "object"
}
```

## EnableAddonResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "applied": {
      "items": {
        "type": "string"
      },
      "title": "Applied",
      "type": "array"
    },
    "failed": {
      "additionalProperties": {
        "$ref": "#/$defs/FailureInfo"
      },
      "title": "Failed",
      "type": "object"
    },
    "message": {
      "title": "Message",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "skipped": {
      "items": {
        "type": "string"
      },
      "title": "Skipped",
      "type": "array"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "partial",
        "skipped",
        "failed"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "server_name"
  ],
  "title": "EnableAddonResponse",
  "type": "object"
}
```

## EventDelivery

```json
{
  "additionalProperties": false,
  "properties": {
    "failed": {
      "default": 0,
      "minimum": 0,
      "title": "Failed",
      "type": "integer"
    },
    "owner": {
      "title": "Owner",
      "type": "string"
    },
    "sent": {
      "default": 0,
      "minimum": 0,
      "title": "Sent",
      "type": "integer"
    },
    "targeted": {
      "default": 0,
      "minimum": 0,
      "title": "Targeted",
      "type": "integer"
    },
    "unavailable": {
      "default": 0,
      "minimum": 0,
      "title": "Unavailable",
      "type": "integer"
    }
  },
  "required": [
    "owner"
  ],
  "title": "EventDelivery",
  "type": "object"
}
```

## EventDiagnostics

```json
{
  "additionalProperties": false,
  "properties": {
    "accepting": {
      "title": "Accepting",
      "type": "boolean"
    },
    "active": {
      "items": {
        "$ref": "#/$defs/EventRecord"
      },
      "title": "Active",
      "type": "array"
    },
    "active_dispatches": {
      "default": 0,
      "title": "Active Dispatches",
      "type": "integer"
    },
    "active_listeners_by_owner": {
      "additionalProperties": {
        "type": "integer"
      },
      "title": "Active Listeners By Owner",
      "type": "object"
    },
    "active_truncated": {
      "default": false,
      "title": "Active Truncated",
      "type": "boolean"
    },
    "emitted": {
      "title": "Emitted",
      "type": "integer"
    },
    "failed_listeners": {
      "title": "Failed Listeners",
      "type": "integer"
    },
    "notification_delivery": {
      "const": "inline",
      "default": "inline",
      "title": "Notification Delivery",
      "type": "string"
    },
    "pending_waits": {
      "default": 0,
      "title": "Pending Waits",
      "type": "integer"
    },
    "pending_workers": {
      "default": 0,
      "title": "Pending Workers",
      "type": "integer"
    },
    "recent": {
      "items": {
        "$ref": "#/$defs/EventRecord"
      },
      "title": "Recent",
      "type": "array"
    },
    "recent_truncated": {
      "default": false,
      "title": "Recent Truncated",
      "type": "boolean"
    },
    "rejections_by_reason": {
      "additionalProperties": {
        "type": "integer"
      },
      "title": "Rejections By Reason",
      "type": "object"
    },
    "subscriptions": {
      "title": "Subscriptions",
      "type": "integer"
    },
    "subscriptions_by_owner": {
      "additionalProperties": {
        "type": "integer"
      },
      "title": "Subscriptions By Owner",
      "type": "object"
    },
    "suppressed": {
      "title": "Suppressed",
      "type": "integer"
    },
    "timeouts_by_owner": {
      "additionalProperties": {
        "type": "integer"
      },
      "title": "Timeouts By Owner",
      "type": "object"
    },
    "workers_by_owner": {
      "additionalProperties": {
        "type": "integer"
      },
      "title": "Workers By Owner",
      "type": "object"
    }
  },
  "required": [
    "accepting",
    "emitted",
    "suppressed",
    "failed_listeners",
    "subscriptions",
    "active",
    "recent"
  ],
  "title": "EventDiagnostics",
  "type": "object"
}
```

## EventFilter

```json
{
  "additionalProperties": false,
  "properties": {
    "correlation_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Correlation Id"
    },
    "operation_name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Operation Name"
    },
    "plugin_name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Plugin Name"
    },
    "sequence_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Sequence Id"
    },
    "server_name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Server Name"
    },
    "source": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Source"
    }
  },
  "title": "EventFilter",
  "type": "object"
}
```

## EventOptions

```json
{
  "additionalProperties": false,
  "properties": {
    "history_limit": {
      "default": 200,
      "maximum": 10000,
      "minimum": 0,
      "title": "History Limit",
      "type": "integer"
    },
    "hook_timeout_seconds": {
      "default": 120,
      "exclusiveMinimum": 0,
      "maximum": 3600,
      "title": "Hook Timeout Seconds",
      "type": "number"
    },
    "listener_timeout_seconds": {
      "default": 30,
      "exclusiveMinimum": 0,
      "maximum": 3600,
      "title": "Listener Timeout Seconds",
      "type": "number"
    },
    "max_active": {
      "default": 256,
      "maximum": 10000,
      "minimum": 1,
      "title": "Max Active",
      "type": "integer"
    },
    "max_depth": {
      "default": 32,
      "maximum": 128,
      "minimum": 1,
      "title": "Max Depth",
      "type": "integer"
    },
    "max_workers": {
      "anyOf": [
        {
          "maximum": 10000,
          "minimum": 1,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Max Workers"
    },
    "max_workers_per_owner": {
      "anyOf": [
        {
          "maximum": 10000,
          "minimum": 1,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Max Workers Per Owner"
    }
  },
  "title": "EventOptions",
  "type": "object"
}
```

## EventRecord

```json
{
  "additionalProperties": false,
  "properties": {
    "cancellation_reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Cancellation Reason"
    },
    "correlation_id": {
      "title": "Correlation Id",
      "type": "string"
    },
    "deliveries": {
      "items": {
        "$ref": "#/$defs/EventDelivery"
      },
      "title": "Deliveries",
      "type": "array"
    },
    "duration_ms": {
      "default": 0,
      "title": "Duration Ms",
      "type": "number"
    },
    "event_id": {
      "title": "Event Id",
      "type": "string"
    },
    "failures": {
      "items": {
        "$ref": "#/$defs/ListenerFailure"
      },
      "title": "Failures",
      "type": "array"
    },
    "listeners": {
      "items": {
        "$ref": "#/$defs/ListenerRecord"
      },
      "title": "Listeners",
      "type": "array"
    },
    "listeners_called": {
      "default": 0,
      "title": "Listeners Called",
      "type": "integer"
    },
    "name": {
      "title": "Name",
      "type": "string"
    },
    "operation_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Operation Id"
    },
    "operation_name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Operation Name"
    },
    "parent_event_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Parent Event Id"
    },
    "phase": {
      "default": "custom",
      "enum": [
        "before",
        "after",
        "custom",
        "lifecycle"
      ],
      "title": "Phase",
      "type": "string"
    },
    "rejection_reason": {
      "anyOf": [
        {
          "enum": [
            "recursion",
            "depth_limit",
            "capacity",
            "shutdown"
          ],
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Rejection Reason"
    },
    "sequence_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Sequence Id"
    },
    "server_name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Server Name"
    },
    "source": {
      "title": "Source",
      "type": "string"
    },
    "status": {
      "enum": [
        "dispatching",
        "completed",
        "partial",
        "cancelled",
        "suppressed"
      ],
      "title": "Status",
      "type": "string"
    },
    "timestamp": {
      "title": "Timestamp",
      "type": "number"
    }
  },
  "required": [
    "event_id",
    "correlation_id",
    "name",
    "source",
    "timestamp",
    "status"
  ],
  "title": "EventRecord",
  "type": "object"
}
```

## EventSubscriptionInfo

```json
{
  "additionalProperties": false,
  "properties": {
    "active": {
      "title": "Active",
      "type": "boolean"
    },
    "after": {
      "default": [],
      "items": {
        "type": "string"
      },
      "title": "After",
      "type": "array"
    },
    "before": {
      "default": [],
      "items": {
        "type": "string"
      },
      "title": "Before",
      "type": "array"
    },
    "calls": {
      "default": 0,
      "title": "Calls",
      "type": "integer"
    },
    "failures": {
      "default": 0,
      "title": "Failures",
      "type": "integer"
    },
    "filters": {
      "anyOf": [
        {
          "$ref": "#/$defs/EventFilter"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "kind": {
      "enum": [
        "kwargs",
        "hook",
        "observer"
      ],
      "title": "Kind",
      "type": "string"
    },
    "last_duration_ms": {
      "default": 0,
      "title": "Last Duration Ms",
      "type": "number"
    },
    "last_status": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Status"
    },
    "listener_id": {
      "title": "Listener Id",
      "type": "string"
    },
    "name": {
      "title": "Name",
      "type": "string"
    },
    "once": {
      "title": "Once",
      "type": "boolean"
    },
    "owner": {
      "title": "Owner",
      "type": "string"
    },
    "priority": {
      "title": "Priority",
      "type": "integer"
    },
    "subscription_id": {
      "title": "Subscription Id",
      "type": "string"
    },
    "timeouts": {
      "default": 0,
      "title": "Timeouts",
      "type": "integer"
    },
    "unresolved_after": {
      "default": [],
      "items": {
        "type": "string"
      },
      "title": "Unresolved After",
      "type": "array"
    },
    "unresolved_before": {
      "default": [],
      "items": {
        "type": "string"
      },
      "title": "Unresolved Before",
      "type": "array"
    }
  },
  "required": [
    "subscription_id",
    "listener_id",
    "name",
    "owner",
    "kind",
    "priority",
    "once",
    "active"
  ],
  "title": "EventSubscriptionInfo",
  "type": "object"
}
```

## EventSubscriptions

```json
{
  "additionalProperties": false,
  "properties": {
    "items": {
      "items": {
        "$ref": "#/$defs/EventSubscriptionInfo"
      },
      "title": "Items",
      "type": "array"
    },
    "total": {
      "default": 0,
      "title": "Total",
      "type": "integer"
    },
    "truncated": {
      "default": false,
      "title": "Truncated",
      "type": "boolean"
    }
  },
  "title": "EventSubscriptions",
  "type": "object"
}
```

## EventsDiagnostics

```json
{
  "additionalProperties": false,
  "properties": {
    "activity": {
      "$ref": "#/$defs/EventDiagnostics"
    },
    "capacity": {
      "$ref": "#/$defs/EventOptions"
    },
    "kind": {
      "const": "events",
      "default": "events",
      "title": "Kind",
      "type": "string"
    },
    "operations": {
      "anyOf": [
        {
          "$ref": "#/$defs/OperationActivity"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "subscriptions": {
      "$ref": "#/$defs/EventSubscriptions"
    },
    "truncated": {
      "default": false,
      "title": "Truncated",
      "type": "boolean"
    }
  },
  "required": [
    "activity",
    "capacity"
  ],
  "title": "EventsDiagnostics",
  "type": "object"
}
```

## ExecutionGroupDetail

```json
{
  "additionalProperties": false,
  "description": "Detailed execution group including all child per-target executions.",
  "properties": {
    "completed_targets": {
      "default": 0,
      "title": "Completed Targets",
      "type": "integer"
    },
    "config_revision": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Config Revision"
    },
    "continue_on_failure": {
      "default": true,
      "title": "Continue On Failure",
      "type": "boolean"
    },
    "correlation_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Correlation Id"
    },
    "created_at": {
      "title": "Created At",
      "type": "string"
    },
    "delay_seconds": {
      "default": 0,
      "title": "Delay Seconds",
      "type": "integer"
    },
    "error": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Error"
    },
    "execution_mode": {
      "default": "parallel",
      "title": "Execution Mode",
      "type": "string"
    },
    "failed_targets": {
      "default": 0,
      "title": "Failed Targets",
      "type": "integer"
    },
    "finished_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Finished At"
    },
    "group_id": {
      "title": "Group Id",
      "type": "string"
    },
    "max_concurrency": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Max Concurrency"
    },
    "options_snapshot": {
      "anyOf": [
        {
          "additionalProperties": {
            "$ref": "#/$defs/JsonValue"
          },
          "type": "object"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Options Snapshot"
    },
    "schedule_id": {
      "title": "Schedule Id",
      "type": "string"
    },
    "skipped_targets": {
      "default": 0,
      "title": "Skipped Targets",
      "type": "integer"
    },
    "slot": {
      "title": "Slot",
      "type": "string"
    },
    "started_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Started At"
    },
    "status": {
      "title": "Status",
      "type": "string"
    },
    "targets": {
      "items": {
        "$ref": "#/$defs/TargetExecutionEntry"
      },
      "title": "Targets",
      "type": "array"
    },
    "task_name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Task Name"
    },
    "total_targets": {
      "default": 0,
      "title": "Total Targets",
      "type": "integer"
    },
    "trigger_type": {
      "default": "scheduled",
      "title": "Trigger Type",
      "type": "string"
    }
  },
  "required": [
    "group_id",
    "schedule_id",
    "slot",
    "status",
    "created_at"
  ],
  "title": "ExecutionGroupDetail",
  "type": "object"
}
```

## ExecutionGroupSummary

```json
{
  "additionalProperties": false,
  "description": "Aggregate summary of a single multi-target schedule occurrence.",
  "properties": {
    "completed_targets": {
      "default": 0,
      "title": "Completed Targets",
      "type": "integer"
    },
    "config_revision": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Config Revision"
    },
    "continue_on_failure": {
      "default": true,
      "title": "Continue On Failure",
      "type": "boolean"
    },
    "correlation_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Correlation Id"
    },
    "created_at": {
      "title": "Created At",
      "type": "string"
    },
    "delay_seconds": {
      "default": 0,
      "title": "Delay Seconds",
      "type": "integer"
    },
    "error": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Error"
    },
    "execution_mode": {
      "default": "parallel",
      "title": "Execution Mode",
      "type": "string"
    },
    "failed_targets": {
      "default": 0,
      "title": "Failed Targets",
      "type": "integer"
    },
    "finished_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Finished At"
    },
    "group_id": {
      "title": "Group Id",
      "type": "string"
    },
    "max_concurrency": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Max Concurrency"
    },
    "options_snapshot": {
      "anyOf": [
        {
          "additionalProperties": {
            "$ref": "#/$defs/JsonValue"
          },
          "type": "object"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Options Snapshot"
    },
    "schedule_id": {
      "title": "Schedule Id",
      "type": "string"
    },
    "skipped_targets": {
      "default": 0,
      "title": "Skipped Targets",
      "type": "integer"
    },
    "slot": {
      "title": "Slot",
      "type": "string"
    },
    "started_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Started At"
    },
    "status": {
      "title": "Status",
      "type": "string"
    },
    "task_name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Task Name"
    },
    "total_targets": {
      "default": 0,
      "title": "Total Targets",
      "type": "integer"
    },
    "trigger_type": {
      "default": "scheduled",
      "title": "Trigger Type",
      "type": "string"
    }
  },
  "required": [
    "group_id",
    "schedule_id",
    "slot",
    "status",
    "created_at"
  ],
  "title": "ExecutionGroupSummary",
  "type": "object"
}
```

## ExecutionPolicy

```json
{
  "additionalProperties": false,
  "description": "Per-schedule multi-target execution strategy and concurrency policy.",
  "properties": {
    "continue_on_failure": {
      "default": true,
      "title": "Continue On Failure",
      "type": "boolean"
    },
    "delay_seconds": {
      "default": 0,
      "maximum": 86400,
      "minimum": 0,
      "title": "Delay Seconds",
      "type": "integer"
    },
    "max_concurrency": {
      "anyOf": [
        {
          "maximum": 32,
          "minimum": 1,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Max Concurrency"
    },
    "mode": {
      "default": "parallel",
      "enum": [
        "parallel",
        "sequential",
        "staggered"
      ],
      "title": "Mode",
      "type": "string"
    },
    "overlap_policy": {
      "default": "skip",
      "enum": [
        "skip",
        "queue",
        "allow"
      ],
      "title": "Overlap Policy",
      "type": "string"
    }
  },
  "title": "ExecutionPolicy",
  "type": "object"
}
```

## ExportWorldRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "export_dir": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Export Dir"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "ExportWorldRequest",
  "type": "object"
}
```

## ExportWorldResponse

```json
{
  "additionalProperties": false,
  "allOf": [
    {
      "if": {
        "properties": {
          "status": {
            "const": "success"
          }
        }
      },
      "then": {
        "properties": {
          "export_file": {
            "not": {
              "type": "null"
            }
          }
        },
        "required": [
          "export_file"
        ]
      }
    }
  ],
  "properties": {
    "export_file": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Export File"
    },
    "message": {
      "title": "Message",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "skipped",
        "partial"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "server_name"
  ],
  "title": "ExportWorldResponse",
  "type": "object"
}
```

## FailureInfo

```json
{
  "additionalProperties": false,
  "properties": {
    "code": {
      "enum": [
        "validation_error",
        "not_found",
        "conflict",
        "forbidden",
        "unauthorized",
        "http_error",
        "operation_canceled",
        "invalid_server_name",
        "server_start_failed",
        "server_stop_failed",
        "server_error",
        "application_error",
        "internal_error",
        "unavailable",
        "operation_incomplete",
        "file_error",
        "storage_error",
        "configuration_error",
        "network_error",
        "system_error"
      ],
      "title": "Code",
      "type": "string"
    },
    "details": {
      "additionalProperties": {
        "$ref": "#/$defs/JsonValue"
      },
      "title": "Details",
      "type": "object"
    },
    "message": {
      "title": "Message",
      "type": "string"
    }
  },
  "required": [
    "code",
    "message"
  ],
  "title": "FailureInfo",
  "type": "object"
}
```

## GetAllGlobalSettingsRequest

```json
{
  "additionalProperties": false,
  "properties": {},
  "title": "GetAllGlobalSettingsRequest",
  "type": "object"
}
```

## GetAllGlobalSettingsResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "settings": {
      "additionalProperties": {
        "$ref": "#/$defs/JsonValue"
      },
      "title": "Settings",
      "type": "object"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "settings"
  ],
  "title": "GetAllGlobalSettingsResponse",
  "type": "object"
}
```

## GetAllKnownPlayersRequest

```json
{
  "additionalProperties": false,
  "description": "Request model for listing/searching/paginating known players.",
  "properties": {
    "group_id": {
      "anyOf": [
        {
          "minimum": 1,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Group Id"
    },
    "limit": {
      "anyOf": [
        {
          "maximum": 500,
          "minimum": 1,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Limit"
    },
    "linked_only": {
      "default": false,
      "title": "Linked Only",
      "type": "boolean"
    },
    "offset": {
      "default": 0,
      "minimum": 0,
      "title": "Offset",
      "type": "integer"
    },
    "q": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Q"
    },
    "server_name": {
      "anyOf": [
        {
          "examples": [
            "example"
          ],
          "minLength": 1,
          "pattern": "^[a-zA-Z0-9_-]+$",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Server Name"
    },
    "sort": {
      "anyOf": [
        {
          "enum": [
            "name",
            "last_seen",
            "first_seen",
            "warnings"
          ],
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Sort"
    },
    "status": {
      "anyOf": [
        {
          "enum": [
            "online",
            "offline",
            "pending"
          ],
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Status"
    }
  },
  "title": "GetAllKnownPlayersRequest",
  "type": "object"
}
```

## GetAllKnownPlayersResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "players": {
      "items": {
        "$ref": "#/$defs/KnownPlayerInfo"
      },
      "title": "Players",
      "type": "array"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    },
    "total": {
      "default": 0,
      "minimum": 0,
      "title": "Total",
      "type": "integer"
    }
  },
  "required": [
    "players"
  ],
  "title": "GetAllKnownPlayersResponse",
  "type": "object"
}
```

## GetAllServerSettingsRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "GetAllServerSettingsRequest",
  "type": "object"
}
```

## GetAllServerSettingsResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "settings": {
      "additionalProperties": {
        "$ref": "#/$defs/JsonValue"
      },
      "title": "Settings",
      "type": "object"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "settings"
  ],
  "title": "GetAllServerSettingsResponse",
  "type": "object"
}
```

## GetAllServersDataRequest

```json
{
  "additionalProperties": false,
  "properties": {},
  "title": "GetAllServersDataRequest",
  "type": "object"
}
```

## GetAllServersDataResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "epoch": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Epoch"
    },
    "errors": {
      "items": {
        "$ref": "#/$defs/ResourceFailure"
      },
      "title": "Errors",
      "type": "array"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "revision": {
      "anyOf": [
        {
          "maximum": 9007199254740991,
          "minimum": 1,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Revision"
    },
    "servers": {
      "items": {
        "$ref": "#/$defs/ServerSummary"
      },
      "title": "Servers",
      "type": "array"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "partial"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "servers"
  ],
  "title": "GetAllServersDataResponse",
  "type": "object"
}
```

## GetAllowlistRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "GetAllowlistRequest",
  "type": "object"
}
```

## GetAllowlistResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "players": {
      "items": {
        "$ref": "#/$defs/AllowlistPlayer"
      },
      "title": "Players",
      "type": "array"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "players"
  ],
  "title": "GetAllowlistResponse",
  "type": "object"
}
```

## GetApplicationDiagnosticsRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "subsystem": {
      "anyOf": [
        {
          "maxLength": 80,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Subsystem"
    }
  },
  "title": "GetApplicationDiagnosticsRequest",
  "type": "object"
}
```

## GetApplicationDiagnosticsResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "collected_at": {
      "title": "Collected At",
      "type": "number"
    },
    "collection": {
      "$ref": "#/$defs/CollectionDiagnostics"
    },
    "counter_scope": {
      "const": "current_instance",
      "default": "current_instance",
      "title": "Counter Scope",
      "type": "string"
    },
    "environment": {
      "$ref": "#/$defs/DiagnosticEnvironment"
    },
    "instance_id": {
      "title": "Instance Id",
      "type": "string"
    },
    "persistence": {
      "$ref": "#/$defs/PersistenceDiagnostics"
    },
    "recent": {
      "anyOf": [
        {
          "$ref": "#/$defs/RecentDiagnosticWindow"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "registry": {
      "$ref": "#/$defs/RegistryDiagnostics"
    },
    "schema_version": {
      "const": 1,
      "default": 1,
      "title": "Schema Version",
      "type": "integer"
    },
    "sections": {
      "items": {
        "$ref": "#/$defs/DiagnosticSection"
      },
      "maxItems": 1000,
      "title": "Sections",
      "type": "array"
    },
    "snapshot_id": {
      "title": "Snapshot Id",
      "type": "string"
    },
    "summary": {
      "$ref": "#/$defs/DiagnosticSummary"
    }
  },
  "required": [
    "instance_id",
    "collected_at",
    "sections",
    "summary",
    "registry",
    "environment",
    "persistence"
  ],
  "title": "GetApplicationDiagnosticsResponse",
  "type": "object"
}
```

## GetApplicationHealthRequest

```json
{
  "additionalProperties": false,
  "properties": {},
  "title": "GetApplicationHealthRequest",
  "type": "object"
}
```

## GetApplicationHealthResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "checked_at": {
      "exclusiveMinimum": 0,
      "title": "Checked At",
      "type": "number"
    },
    "checks": {
      "additionalProperties": {
        "$ref": "#/$defs/HealthCheck"
      },
      "title": "Checks",
      "type": "object"
    },
    "health": {
      "enum": [
        "healthy",
        "degraded",
        "unhealthy"
      ],
      "title": "Health",
      "type": "string"
    },
    "instance_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Instance Id"
    },
    "lifecycle": {
      "$ref": "#/$defs/LifecyclePhase"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "pid": {
      "exclusiveMinimum": 0,
      "title": "Pid",
      "type": "integer"
    },
    "ready": {
      "title": "Ready",
      "type": "boolean"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    },
    "version": {
      "title": "Version",
      "type": "string"
    }
  },
  "required": [
    "pid",
    "version",
    "ready",
    "lifecycle",
    "health",
    "checks",
    "checked_at"
  ],
  "title": "GetApplicationHealthResponse",
  "type": "object"
}
```

## GetApplicationMetricsRequest

```json
{
  "additionalProperties": false,
  "properties": {},
  "title": "GetApplicationMetricsRequest",
  "type": "object"
}
```

## GetApplicationMetricsResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "epoch": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Epoch"
    },
    "history": {
      "items": {
        "$ref": "#/$defs/MetricsSample"
      },
      "title": "History",
      "type": "array"
    },
    "history_limit": {
      "exclusiveMinimum": 0,
      "maximum": 180,
      "title": "History Limit",
      "type": "integer"
    },
    "interval_seconds": {
      "exclusiveMinimum": 0,
      "title": "Interval Seconds",
      "type": "number"
    },
    "latest": {
      "$ref": "#/$defs/MetricsSample"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "revision": {
      "anyOf": [
        {
          "maximum": 9007199254740991,
          "minimum": 1,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Revision"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "latest",
    "history",
    "interval_seconds",
    "history_limit"
  ],
  "title": "GetApplicationMetricsResponse",
  "type": "object"
}
```

## GetApplicationStorageRequest

```json
{
  "additionalProperties": false,
  "description": "Request application-wide storage breakdown and host disk space.",
  "properties": {
    "refresh": {
      "default": false,
      "title": "Refresh",
      "type": "boolean"
    }
  },
  "title": "GetApplicationStorageRequest",
  "type": "object"
}
```

## GetApplicationStorageResponse

```json
{
  "additionalProperties": false,
  "description": "Response containing BSM storage totals, per-server/plugin/DB breakdowns, and host disk space.",
  "properties": {
    "app_logs_bytes": {
      "default": 0,
      "minimum": 0,
      "title": "App Logs Bytes",
      "type": "integer"
    },
    "backups_total_bytes": {
      "minimum": 0,
      "title": "Backups Total Bytes",
      "type": "integer"
    },
    "bsm_total_bytes": {
      "minimum": 0,
      "title": "Bsm Total Bytes",
      "type": "integer"
    },
    "cached": {
      "default": false,
      "title": "Cached",
      "type": "boolean"
    },
    "computed_at": {
      "format": "date-time",
      "title": "Computed At",
      "type": "string"
    },
    "content_addons_bytes": {
      "minimum": 0,
      "title": "Content Addons Bytes",
      "type": "integer"
    },
    "content_worlds_bytes": {
      "minimum": 0,
      "title": "Content Worlds Bytes",
      "type": "integer"
    },
    "database": {
      "$ref": "#/$defs/DatabaseStorageInfo"
    },
    "disks": {
      "items": {
        "$ref": "#/$defs/DiskUsageInfo"
      },
      "title": "Disks",
      "type": "array"
    },
    "downloads_bytes": {
      "minimum": 0,
      "title": "Downloads Bytes",
      "type": "integer"
    },
    "downloads_cache_bytes": {
      "default": 0,
      "minimum": 0,
      "title": "Downloads Cache Bytes",
      "type": "integer"
    },
    "downloads_custom_bytes": {
      "minimum": 0,
      "title": "Downloads Custom Bytes",
      "type": "integer"
    },
    "downloads_files_count": {
      "default": 0,
      "minimum": 0,
      "title": "Downloads Files Count",
      "type": "integer"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "plugin_data_bytes": {
      "default": 0,
      "minimum": 0,
      "title": "Plugin Data Bytes",
      "type": "integer"
    },
    "plugins": {
      "items": {
        "$ref": "#/$defs/PluginStorageInfo"
      },
      "title": "Plugins",
      "type": "array"
    },
    "plugins_bytes": {
      "default": 0,
      "minimum": 0,
      "title": "Plugins Bytes",
      "type": "integer"
    },
    "servers": {
      "items": {
        "$ref": "#/$defs/ServerStorageSummary"
      },
      "title": "Servers",
      "type": "array"
    },
    "servers_total_bytes": {
      "minimum": 0,
      "title": "Servers Total Bytes",
      "type": "integer"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    },
    "themes_bytes": {
      "default": 0,
      "minimum": 0,
      "title": "Themes Bytes",
      "type": "integer"
    }
  },
  "required": [
    "servers_total_bytes",
    "backups_total_bytes",
    "content_worlds_bytes",
    "content_addons_bytes",
    "downloads_bytes",
    "downloads_custom_bytes",
    "bsm_total_bytes",
    "computed_at"
  ],
  "title": "GetApplicationStorageResponse",
  "type": "object"
}
```

## GetBedrockProcessInfoRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "GetBedrockProcessInfoRequest",
  "type": "object"
}
```

## GetBedrockProcessInfoResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "epoch": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Epoch"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "process_info": {
      "anyOf": [
        {
          "$ref": "#/$defs/ProcessInfo"
        },
        {
          "type": "null"
        }
      ]
    },
    "revision": {
      "anyOf": [
        {
          "maximum": 9007199254740991,
          "minimum": 1,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Revision"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "process_info"
  ],
  "title": "GetBedrockProcessInfoResponse",
  "type": "object"
}
```

## GetDiagnosticActivityRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "correlation_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Correlation Id"
    },
    "limit": {
      "default": 100,
      "maximum": 200,
      "minimum": 1,
      "title": "Limit",
      "type": "integer"
    },
    "name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Name"
    },
    "operation_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Operation Id"
    },
    "operation_name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Operation Name"
    },
    "owner": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Owner"
    },
    "phase": {
      "anyOf": [
        {
          "enum": [
            "before",
            "after",
            "custom",
            "lifecycle"
          ],
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Phase"
    },
    "sequence_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Sequence Id"
    },
    "server_name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Server Name"
    },
    "source": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Source"
    },
    "status": {
      "anyOf": [
        {
          "enum": [
            "dispatching",
            "completed",
            "partial",
            "cancelled",
            "suppressed"
          ],
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Status"
    }
  },
  "title": "GetDiagnosticActivityRequest",
  "type": "object"
}
```

## GetDiagnosticActivityResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "events": {
      "anyOf": [
        {
          "$ref": "#/$defs/EventDiagnostics"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "issues": {
      "items": {
        "$ref": "#/$defs/DiagnosticIssue"
      },
      "maxItems": 3,
      "title": "Issues",
      "type": "array"
    },
    "operations": {
      "anyOf": [
        {
          "$ref": "#/$defs/OperationActivity"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "scope": {
      "const": "application",
      "default": "application",
      "title": "Scope",
      "type": "string"
    },
    "subscriptions": {
      "anyOf": [
        {
          "$ref": "#/$defs/EventSubscriptions"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "truncated": {
      "default": false,
      "title": "Truncated",
      "type": "boolean"
    }
  },
  "title": "GetDiagnosticActivityResponse",
  "type": "object"
}
```

## GetDiagnosticHistoryRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "code": {
      "anyOf": [
        {
          "maxLength": 80,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Code"
    },
    "correlation_id": {
      "anyOf": [
        {
          "maxLength": 160,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Correlation Id"
    },
    "cursor": {
      "anyOf": [
        {
          "maxLength": 512,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Cursor"
    },
    "instance_id": {
      "anyOf": [
        {
          "maxLength": 32,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Instance Id"
    },
    "limit": {
      "default": 100,
      "maximum": 200,
      "minimum": 1,
      "title": "Limit",
      "type": "integer"
    },
    "operation_id": {
      "anyOf": [
        {
          "maxLength": 160,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Operation Id"
    },
    "outcome": {
      "anyOf": [
        {
          "enum": [
            "completed",
            "failed",
            "cancelled"
          ],
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Outcome"
    },
    "owner": {
      "anyOf": [
        {
          "maxLength": 160,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Owner"
    },
    "subsystem": {
      "anyOf": [
        {
          "maxLength": 80,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Subsystem"
    }
  },
  "title": "GetDiagnosticHistoryRequest",
  "type": "object"
}
```

## GetDiagnosticHistoryResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "available": {
      "title": "Available",
      "type": "boolean"
    },
    "next_cursor": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Next Cursor"
    },
    "records": {
      "items": {
        "$ref": "#/$defs/DiagnosticRecord"
      },
      "title": "Records",
      "type": "array"
    },
    "truncated": {
      "title": "Truncated",
      "type": "boolean"
    }
  },
  "required": [
    "records",
    "available",
    "truncated"
  ],
  "title": "GetDiagnosticHistoryResponse",
  "type": "object"
}
```

## GetDiagnosticReportRequest

```json
{
  "additionalProperties": false,
  "properties": {},
  "title": "GetDiagnosticReportRequest",
  "type": "object"
}
```

## GetDiagnosticReportResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "generated_at": {
      "title": "Generated At",
      "type": "number"
    },
    "history": {
      "$ref": "#/$defs/DiagnosticHistory"
    },
    "report_id": {
      "title": "Report Id",
      "type": "string"
    },
    "runs": {
      "anyOf": [
        {
          "$ref": "#/$defs/DiagnosticRuns"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "snapshot": {
      "$ref": "#/$defs/DiagnosticSnapshot"
    }
  },
  "required": [
    "snapshot",
    "history"
  ],
  "title": "GetDiagnosticReportResponse",
  "type": "object"
}
```

## GetDiagnosticRunsRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "limit": {
      "default": 20,
      "maximum": 50,
      "minimum": 1,
      "title": "Limit",
      "type": "integer"
    }
  },
  "title": "GetDiagnosticRunsRequest",
  "type": "object"
}
```

## GetDiagnosticRunsResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "available": {
      "title": "Available",
      "type": "boolean"
    },
    "runs": {
      "items": {
        "$ref": "#/$defs/DiagnosticRun"
      },
      "title": "Runs",
      "type": "array"
    },
    "truncated": {
      "title": "Truncated",
      "type": "boolean"
    }
  },
  "required": [
    "runs",
    "available",
    "truncated"
  ],
  "title": "GetDiagnosticRunsResponse",
  "type": "object"
}
```

## GetDiagnosticTraceRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "correlation_id": {
      "maxLength": 160,
      "minLength": 1,
      "title": "Correlation Id",
      "type": "string"
    },
    "cursor": {
      "anyOf": [
        {
          "maxLength": 512,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Cursor"
    },
    "limit": {
      "default": 100,
      "maximum": 200,
      "minimum": 1,
      "title": "Limit",
      "type": "integer"
    }
  },
  "required": [
    "correlation_id"
  ],
  "title": "GetDiagnosticTraceRequest",
  "type": "object"
}
```

## GetDiagnosticTraceResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "correlation_id": {
      "title": "Correlation Id",
      "type": "string"
    },
    "events": {
      "anyOf": [
        {
          "$ref": "#/$defs/EventDiagnostics"
        },
        {
          "type": "null"
        }
      ]
    },
    "events_available": {
      "default": false,
      "title": "Events Available",
      "type": "boolean"
    },
    "history": {
      "$ref": "#/$defs/DiagnosticHistory"
    },
    "issues": {
      "items": {
        "$ref": "#/$defs/DiagnosticIssue"
      },
      "maxItems": 4,
      "title": "Issues",
      "type": "array"
    },
    "operations": {
      "anyOf": [
        {
          "$ref": "#/$defs/OperationActivity"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "operations_available": {
      "default": false,
      "title": "Operations Available",
      "type": "boolean"
    },
    "tasks": {
      "items": {
        "$ref": "#/$defs/TaskDiagnostic"
      },
      "title": "Tasks",
      "type": "array"
    },
    "tasks_available": {
      "title": "Tasks Available",
      "type": "boolean"
    },
    "truncated": {
      "default": false,
      "title": "Truncated",
      "type": "boolean"
    }
  },
  "required": [
    "correlation_id",
    "events",
    "tasks",
    "tasks_available",
    "history"
  ],
  "title": "GetDiagnosticTraceResponse",
  "type": "object"
}
```

## GetExecutionGroupRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "group_id": {
      "pattern": "^[a-zA-Z0-9_.-]{1,64}$",
      "title": "Group Id",
      "type": "string"
    }
  },
  "required": [
    "group_id"
  ],
  "title": "GetExecutionGroupRequest",
  "type": "object"
}
```

## GetGlobalBansRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "include_expired": {
      "default": true,
      "title": "Include Expired",
      "type": "boolean"
    }
  },
  "title": "GetGlobalBansRequest",
  "type": "object"
}
```

## GetGlobalBansResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "bans": {
      "items": {
        "$ref": "#/$defs/BanInfo"
      },
      "title": "Bans",
      "type": "array"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "bans"
  ],
  "title": "GetGlobalBansResponse",
  "type": "object"
}
```

## GetGlobalSettingRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "key": {
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Key",
      "type": "string"
    }
  },
  "required": [
    "key"
  ],
  "title": "GetGlobalSettingRequest",
  "type": "object"
}
```

## GetGlobalSettingResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    },
    "value": {
      "$ref": "#/$defs/JsonValue"
    }
  },
  "required": [
    "value"
  ],
  "title": "GetGlobalSettingResponse",
  "type": "object"
}
```

## GetMyPlayerProfileRequest

```json
{
  "additionalProperties": false,
  "description": "Request model for reading the current user's linked player profile(s).",
  "properties": {
    "user_id": {
      "minimum": 1,
      "title": "User Id",
      "type": "integer"
    }
  },
  "required": [
    "user_id"
  ],
  "title": "GetMyPlayerProfileRequest",
  "type": "object"
}
```

## GetMyPlayerProfileResponse

```json
{
  "additionalProperties": false,
  "description": "Response model for the authenticated user's linked player profile(s).",
  "properties": {
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "players": {
      "items": {
        "$ref": "#/$defs/MyPlayerProfile"
      },
      "title": "Players",
      "type": "array"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "title": "GetMyPlayerProfileResponse",
  "type": "object"
}
```

## GetPacketLimitConfigRequest

```json
{
  "additionalProperties": false,
  "description": "Request model for reading ``packetlimitconfig.json``.",
  "properties": {
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "GetPacketLimitConfigRequest",
  "type": "object"
}
```

## GetPacketLimitConfigResponse

```json
{
  "additionalProperties": false,
  "description": "Response model containing parsed and raw ``packetlimitconfig.json``.",
  "properties": {
    "config": {
      "$ref": "#/$defs/PacketLimitConfig"
    },
    "exists": {
      "title": "Exists",
      "type": "boolean"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "raw_content": {
      "default": "",
      "title": "Raw Content",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "server_name",
    "exists",
    "config"
  ],
  "title": "GetPacketLimitConfigResponse",
  "type": "object"
}
```

## GetPermissionsRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "GetPermissionsRequest",
  "type": "object"
}
```

## GetPermissionsResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "permissions": {
      "items": {
        "$ref": "#/$defs/PlayerPermission"
      },
      "title": "Permissions",
      "type": "array"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "permissions"
  ],
  "title": "GetPermissionsResponse",
  "type": "object"
}
```

## GetPlayerAccessRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "player_id": {
      "minimum": 1,
      "title": "Player Id",
      "type": "integer"
    }
  },
  "required": [
    "player_id"
  ],
  "title": "GetPlayerAccessRequest",
  "type": "object"
}
```

## GetPlayerAccessResponse

```json
{
  "additionalProperties": false,
  "description": "Cross-server access matrix for a single player.",
  "properties": {
    "global_ban": {
      "anyOf": [
        {
          "$ref": "#/$defs/BanInfo"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "name": {
      "title": "Name",
      "type": "string"
    },
    "player_id": {
      "title": "Player Id",
      "type": "integer"
    },
    "servers": {
      "items": {
        "$ref": "#/$defs/PlayerServerAccessInfo"
      },
      "title": "Servers",
      "type": "array"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    },
    "xuid": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Xuid"
    }
  },
  "required": [
    "player_id",
    "name"
  ],
  "title": "GetPlayerAccessResponse",
  "type": "object"
}
```

## GetPlayerActivityRequest

```json
{
  "additionalProperties": false,
  "description": "Request model for fleet-wide or per-server player activity analytics.",
  "properties": {
    "inactive_days": {
      "default": 30,
      "maximum": 3650,
      "minimum": 1,
      "title": "Inactive Days",
      "type": "integer"
    },
    "inactive_limit": {
      "default": 50,
      "maximum": 200,
      "minimum": 1,
      "title": "Inactive Limit",
      "type": "integer"
    },
    "server_name": {
      "anyOf": [
        {
          "examples": [
            "example"
          ],
          "minLength": 1,
          "pattern": "^[a-zA-Z0-9_-]+$",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Server Name"
    }
  },
  "title": "GetPlayerActivityRequest",
  "type": "object"
}
```

## GetPlayerActivityResponse

```json
{
  "additionalProperties": false,
  "description": "Response model for player activity analytics, peak concurrency, and inactive players.",
  "properties": {
    "active_30d": {
      "minimum": 0,
      "title": "Active 30D",
      "type": "integer"
    },
    "active_7d": {
      "minimum": 0,
      "title": "Active 7D",
      "type": "integer"
    },
    "inactive_days": {
      "minimum": 1,
      "title": "Inactive Days",
      "type": "integer"
    },
    "inactive_players": {
      "items": {
        "$ref": "#/$defs/InactivePlayerInfo"
      },
      "title": "Inactive Players",
      "type": "array"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "peak_concurrent_30d": {
      "minimum": 0,
      "title": "Peak Concurrent 30D",
      "type": "integer"
    },
    "peak_concurrent_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Peak Concurrent At"
    },
    "server_name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Server Name"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    },
    "total_known_players": {
      "minimum": 0,
      "title": "Total Known Players",
      "type": "integer"
    },
    "total_playtime_seconds": {
      "minimum": 0,
      "title": "Total Playtime Seconds",
      "type": "integer"
    },
    "total_sessions": {
      "minimum": 0,
      "title": "Total Sessions",
      "type": "integer"
    }
  },
  "required": [
    "total_known_players",
    "active_7d",
    "active_30d",
    "total_playtime_seconds",
    "total_sessions",
    "peak_concurrent_30d",
    "inactive_days"
  ],
  "title": "GetPlayerActivityResponse",
  "type": "object"
}
```

## GetPlayerCustomValueRequest

```json
{
  "additionalProperties": false,
  "description": "Read a custom dot-path key from a player's plugin metadata.",
  "properties": {
    "key": {
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Key",
      "type": "string"
    },
    "player_id": {
      "minimum": 1,
      "title": "Player Id",
      "type": "integer"
    }
  },
  "required": [
    "player_id",
    "key"
  ],
  "title": "GetPlayerCustomValueRequest",
  "type": "object"
}
```

## GetPlayerCustomValueResponse

```json
{
  "additionalProperties": false,
  "description": "Response model for reading a player custom key.",
  "properties": {
    "found": {
      "title": "Found",
      "type": "boolean"
    },
    "key": {
      "title": "Key",
      "type": "string"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "player_id": {
      "title": "Player Id",
      "type": "integer"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    },
    "value": {
      "$ref": "#/$defs/JsonValue",
      "default": null
    }
  },
  "required": [
    "player_id",
    "key",
    "found"
  ],
  "title": "GetPlayerCustomValueResponse",
  "type": "object"
}
```

## GetPlayerHistoryRequest

```json
{
  "additionalProperties": false,
  "description": "Request model for reading a player's session history.",
  "properties": {
    "limit": {
      "default": 50,
      "maximum": 200,
      "minimum": 1,
      "title": "Limit",
      "type": "integer"
    },
    "offset": {
      "default": 0,
      "minimum": 0,
      "title": "Offset",
      "type": "integer"
    },
    "player_id": {
      "minimum": 1,
      "title": "Player Id",
      "type": "integer"
    },
    "server_name": {
      "anyOf": [
        {
          "examples": [
            "example"
          ],
          "minLength": 1,
          "pattern": "^[a-zA-Z0-9_-]+$",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Server Name"
    },
    "since": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Since"
    },
    "until": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Until"
    }
  },
  "required": [
    "player_id"
  ],
  "title": "GetPlayerHistoryRequest",
  "type": "object"
}
```

## GetPlayerHistoryResponse

```json
{
  "additionalProperties": false,
  "description": "Response model for a player's session history, playtime totals, and past gamertags.",
  "properties": {
    "filtered_total": {
      "default": 0,
      "minimum": 0,
      "title": "Filtered Total",
      "type": "integer"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "name_history": {
      "items": {
        "$ref": "#/$defs/PlayerNameHistoryEntry"
      },
      "title": "Name History",
      "type": "array"
    },
    "per_server": {
      "items": {
        "$ref": "#/$defs/PlayerServerPlaytime"
      },
      "title": "Per Server",
      "type": "array"
    },
    "player_id": {
      "title": "Player Id",
      "type": "integer"
    },
    "sessions": {
      "items": {
        "$ref": "#/$defs/PlayerSessionInfo"
      },
      "title": "Sessions",
      "type": "array"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    },
    "total_playtime_seconds": {
      "minimum": 0,
      "title": "Total Playtime Seconds",
      "type": "integer"
    },
    "total_sessions": {
      "minimum": 0,
      "title": "Total Sessions",
      "type": "integer"
    }
  },
  "required": [
    "player_id",
    "total_sessions",
    "total_playtime_seconds"
  ],
  "title": "GetPlayerHistoryResponse",
  "type": "object"
}
```

## GetPlayerLeaderboardRequest

```json
{
  "additionalProperties": false,
  "description": "Request model for player playtime/sessions leaderboard.",
  "properties": {
    "limit": {
      "default": 25,
      "maximum": 100,
      "minimum": 1,
      "title": "Limit",
      "type": "integer"
    },
    "metric": {
      "default": "playtime",
      "enum": [
        "playtime",
        "sessions"
      ],
      "title": "Metric",
      "type": "string"
    },
    "server_name": {
      "anyOf": [
        {
          "examples": [
            "example"
          ],
          "minLength": 1,
          "pattern": "^[a-zA-Z0-9_-]+$",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Server Name"
    },
    "window_days": {
      "anyOf": [
        {
          "maximum": 3650,
          "minimum": 1,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Window Days"
    }
  },
  "title": "GetPlayerLeaderboardRequest",
  "type": "object"
}
```

## GetPlayerLeaderboardResponse

```json
{
  "additionalProperties": false,
  "description": "Response model for player playtime/sessions leaderboard.",
  "properties": {
    "entries": {
      "items": {
        "$ref": "#/$defs/PlayerLeaderboardEntry"
      },
      "title": "Entries",
      "type": "array"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "metric": {
      "enum": [
        "playtime",
        "sessions"
      ],
      "title": "Metric",
      "type": "string"
    },
    "server_name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Server Name"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    },
    "window_days": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Window Days"
    }
  },
  "required": [
    "metric"
  ],
  "title": "GetPlayerLeaderboardResponse",
  "type": "object"
}
```

## GetPlayerModerationRequest

```json
{
  "additionalProperties": false,
  "description": "Request model for reading a player's moderation history.",
  "properties": {
    "action": {
      "anyOf": [
        {
          "enum": [
            "ban",
            "unban",
            "kick",
            "warn",
            "dispute",
            "void",
            "restore"
          ],
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Action"
    },
    "limit": {
      "default": 50,
      "maximum": 200,
      "minimum": 1,
      "title": "Limit",
      "type": "integer"
    },
    "offset": {
      "default": 0,
      "minimum": 0,
      "title": "Offset",
      "type": "integer"
    },
    "player_id": {
      "minimum": 1,
      "title": "Player Id",
      "type": "integer"
    }
  },
  "required": [
    "player_id"
  ],
  "title": "GetPlayerModerationRequest",
  "type": "object"
}
```

## GetPlayerModerationResponse

```json
{
  "additionalProperties": false,
  "description": "Response model for a player's moderation history.",
  "properties": {
    "events": {
      "items": {
        "$ref": "#/$defs/PlayerModerationEventInfo"
      },
      "title": "Events",
      "type": "array"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "player_id": {
      "title": "Player Id",
      "type": "integer"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    },
    "total": {
      "minimum": 0,
      "title": "Total",
      "type": "integer"
    }
  },
  "required": [
    "player_id",
    "total"
  ],
  "title": "GetPlayerModerationResponse",
  "type": "object"
}
```

## GetPlayerRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "player_id": {
      "minimum": 1,
      "title": "Player Id",
      "type": "integer"
    }
  },
  "required": [
    "player_id"
  ],
  "title": "GetPlayerRequest",
  "type": "object"
}
```

## GetPlayerResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "player": {
      "$ref": "#/$defs/KnownPlayerInfo"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "player"
  ],
  "title": "GetPlayerResponse",
  "type": "object"
}
```

## GetPluginSettingRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "key": {
      "anyOf": [
        {
          "minLength": 1,
          "pattern": ".*\\S.*",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Key"
    },
    "scope": {
      "default": "plugin",
      "enum": [
        "plugin",
        "global",
        "server"
      ],
      "title": "Scope",
      "type": "string"
    },
    "server_name": {
      "anyOf": [
        {
          "examples": [
            "example"
          ],
          "minLength": 1,
          "pattern": "^[a-zA-Z0-9_-]+$",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Server Name"
    }
  },
  "title": "GetPluginSettingRequest",
  "type": "object"
}
```

## GetPluginSettingResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    },
    "value": {
      "$ref": "#/$defs/JsonValue"
    }
  },
  "required": [
    "value"
  ],
  "title": "GetPluginSettingResponse",
  "type": "object"
}
```

## GetPluginStatusesRequest

```json
{
  "additionalProperties": false,
  "properties": {},
  "title": "GetPluginStatusesRequest",
  "type": "object"
}
```

## GetPluginStatusesResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "plugins": {
      "additionalProperties": {
        "$ref": "#/$defs/PluginInfo"
      },
      "title": "Plugins",
      "type": "object"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "plugins"
  ],
  "title": "GetPluginStatusesResponse",
  "type": "object"
}
```

## GetPropertiesRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "GetPropertiesRequest",
  "type": "object"
}
```

## GetPropertiesResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "properties": {
      "additionalProperties": {
        "type": "string"
      },
      "title": "Properties",
      "type": "object"
    },
    "raw_content": {
      "title": "Raw Content",
      "type": "string"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "properties",
    "raw_content"
  ],
  "title": "GetPropertiesResponse",
  "type": "object"
}
```

## GetRawPropertiesRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "GetRawPropertiesRequest",
  "type": "object"
}
```

## GetRawPropertiesResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "raw_content": {
      "title": "Raw Content",
      "type": "string"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "raw_content"
  ],
  "title": "GetRawPropertiesResponse",
  "type": "object"
}
```

## GetServerBansRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "include_expired": {
      "default": true,
      "title": "Include Expired",
      "type": "boolean"
    },
    "include_global": {
      "default": false,
      "title": "Include Global",
      "type": "boolean"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "GetServerBansRequest",
  "type": "object"
}
```

## GetServerBansResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "bans": {
      "items": {
        "$ref": "#/$defs/BanInfo"
      },
      "title": "Bans",
      "type": "array"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "bans"
  ],
  "title": "GetServerBansResponse",
  "type": "object"
}
```

## GetServerProcessRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "GetServerProcessRequest",
  "type": "object"
}
```

## GetServerProcessResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "process": {
      "$ref": "#/$defs/ServerProcessStatus"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "server_name",
    "process"
  ],
  "title": "GetServerProcessResponse",
  "type": "object"
}
```

## GetServerRunningStatusRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "GetServerRunningStatusRequest",
  "type": "object"
}
```

## GetServerRunningStatusResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "epoch": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Epoch"
    },
    "is_running": {
      "title": "Is Running",
      "type": "boolean"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "revision": {
      "anyOf": [
        {
          "maximum": 9007199254740991,
          "minimum": 1,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Revision"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "is_running"
  ],
  "title": "GetServerRunningStatusResponse",
  "type": "object"
}
```

## GetServerSettingRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "key": {
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Key",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name",
    "key"
  ],
  "title": "GetServerSettingRequest",
  "type": "object"
}
```

## GetServerSettingResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    },
    "value": {
      "$ref": "#/$defs/JsonValue"
    }
  },
  "required": [
    "value"
  ],
  "title": "GetServerSettingResponse",
  "type": "object"
}
```

## GetServerStorageRequest

```json
{
  "additionalProperties": false,
  "description": "Request storage breakdown for a single server.",
  "properties": {
    "refresh": {
      "default": false,
      "title": "Refresh",
      "type": "boolean"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "GetServerStorageRequest",
  "type": "object"
}
```

## GetServerStorageResponse

```json
{
  "additionalProperties": false,
  "description": "Response containing a server's detailed storage breakdown.",
  "properties": {
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    },
    "storage": {
      "$ref": "#/$defs/ServerStorageBreakdown"
    }
  },
  "required": [
    "storage"
  ],
  "title": "GetServerStorageResponse",
  "type": "object"
}
```

## GetServerSummaryRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "GetServerSummaryRequest",
  "type": "object"
}
```

## GetServerSummaryResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    },
    "summary": {
      "$ref": "#/$defs/ServerSummary"
    }
  },
  "required": [
    "summary"
  ],
  "title": "GetServerSummaryResponse",
  "type": "object"
}
```

## GetSystemAndAppInfoRequest

```json
{
  "additionalProperties": false,
  "properties": {},
  "title": "GetSystemAndAppInfoRequest",
  "type": "object"
}
```

## GetSystemAndAppInfoResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "app_version": {
      "title": "App Version",
      "type": "string"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "os_type": {
      "title": "Os Type",
      "type": "string"
    },
    "splash_text": {
      "title": "Splash Text",
      "type": "string"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    },
    "timezone": {
      "default": "UTC",
      "title": "Timezone",
      "type": "string"
    }
  },
  "required": [
    "os_type",
    "app_version",
    "splash_text"
  ],
  "title": "GetSystemAndAppInfoResponse",
  "type": "object"
}
```

## GetValidServerNamesRequest

```json
{
  "additionalProperties": false,
  "properties": {},
  "title": "GetValidServerNamesRequest",
  "type": "object"
}
```

## GetValidServerNamesResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "server_names": {
      "items": {
        "examples": [
          "example"
        ],
        "minLength": 1,
        "pattern": "^[a-zA-Z0-9_-]+$",
        "type": "string"
      },
      "title": "Server Names",
      "type": "array"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "server_names"
  ],
  "title": "GetValidServerNamesResponse",
  "type": "object"
}
```

## GetWorldNameRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "GetWorldNameRequest",
  "type": "object"
}
```

## GetWorldNameResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    },
    "world_name": {
      "title": "World Name",
      "type": "string"
    }
  },
  "required": [
    "world_name"
  ],
  "title": "GetWorldNameResponse",
  "type": "object"
}
```

## HealthCheck

```json
{
  "additionalProperties": false,
  "properties": {
    "healthy": {
      "title": "Healthy",
      "type": "boolean"
    },
    "message": {
      "title": "Message",
      "type": "string"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "healthy"
  ],
  "title": "HealthCheck",
  "type": "object"
}
```

## ImportAddonRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "addon_file_paths": {
      "items": {
        "minLength": 1,
        "pattern": ".*\\S.*",
        "type": "string"
      },
      "minItems": 1,
      "title": "Addon File Paths",
      "type": "array"
    },
    "restart_only_on_success": {
      "default": true,
      "title": "Restart Only On Success",
      "type": "boolean"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "stop_start_server": {
      "default": false,
      "title": "Stop Start Server",
      "type": "boolean"
    }
  },
  "required": [
    "server_name",
    "addon_file_paths"
  ],
  "title": "ImportAddonRequest",
  "type": "object"
}
```

## ImportAddonResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "applied": {
      "items": {
        "type": "string"
      },
      "title": "Applied",
      "type": "array"
    },
    "failed": {
      "additionalProperties": {
        "$ref": "#/$defs/FailureInfo"
      },
      "title": "Failed",
      "type": "object"
    },
    "message": {
      "title": "Message",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "skipped": {
      "items": {
        "type": "string"
      },
      "title": "Skipped",
      "type": "array"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "partial",
        "skipped",
        "failed"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "server_name"
  ],
  "title": "ImportAddonResponse",
  "type": "object"
}
```

## ImportWorldRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "selected_file_path": {
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Selected File Path",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "stop_start_server": {
      "default": true,
      "title": "Stop Start Server",
      "type": "boolean"
    }
  },
  "required": [
    "server_name",
    "selected_file_path"
  ],
  "title": "ImportWorldRequest",
  "type": "object"
}
```

## ImportWorldResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "title": "Message",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "skipped",
        "partial"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "server_name"
  ],
  "title": "ImportWorldResponse",
  "type": "object"
}
```

## InactivePlayerInfo

```json
{
  "additionalProperties": false,
  "description": "Summary of an inactive player candidate.",
  "properties": {
    "alias": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Alias"
    },
    "days_inactive": {
      "minimum": 0,
      "title": "Days Inactive",
      "type": "integer"
    },
    "last_seen_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Seen At"
    },
    "last_server": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Server"
    },
    "name": {
      "title": "Name",
      "type": "string"
    },
    "player_id": {
      "title": "Player Id",
      "type": "integer"
    },
    "xuid": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Xuid"
    }
  },
  "required": [
    "player_id",
    "name",
    "days_inactive"
  ],
  "title": "InactivePlayerInfo",
  "type": "object"
}
```

## InspectSnapshotRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "backup_id": {
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Backup Id",
      "type": "string"
    },
    "recovery_key": {
      "anyOf": [
        {
          "format": "password",
          "type": "string",
          "writeOnly": true
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Recovery Key"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name",
    "backup_id"
  ],
  "title": "InspectSnapshotRequest",
  "type": "object"
}
```

## InspectSnapshotResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "backup": {
      "$ref": "#/$defs/BackupSummary"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "backup"
  ],
  "title": "InspectSnapshotResponse",
  "type": "object"
}
```

## InstallNewServerRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "server_zip_path": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Server Zip Path"
    },
    "target_version": {
      "default": "LATEST",
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Target Version",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "InstallNewServerRequest",
  "type": "object"
}
```

## InstallNewServerResponse

```json
{
  "additionalProperties": false,
  "allOf": [
    {
      "if": {
        "properties": {
          "status": {
            "const": "success"
          }
        }
      },
      "then": {
        "properties": {
          "version": {
            "not": {
              "type": "null"
            }
          }
        },
        "required": [
          "version"
        ]
      }
    }
  ],
  "properties": {
    "message": {
      "title": "Message",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "skipped",
        "partial"
      ],
      "title": "Status",
      "type": "string"
    },
    "version": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Version"
    }
  },
  "required": [
    "message",
    "server_name"
  ],
  "title": "InstallNewServerResponse",
  "type": "object"
}
```

## InstalledAddon

```json
{
  "additionalProperties": false,
  "properties": {
    "active_subpack": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Active Subpack"
    },
    "icon": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Icon"
    },
    "name": {
      "title": "Name",
      "type": "string"
    },
    "path": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Path"
    },
    "size_bytes": {
      "anyOf": [
        {
          "minimum": 0,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Size Bytes"
    },
    "status": {
      "enum": [
        "ACTIVE",
        "INACTIVE",
        "ORPHANED"
      ],
      "title": "Status",
      "type": "string"
    },
    "subpacks": {
      "items": {
        "$ref": "#/$defs/Subpack"
      },
      "title": "Subpacks",
      "type": "array"
    },
    "uuid": {
      "title": "Uuid",
      "type": "string"
    },
    "version": {
      "items": {
        "type": "integer"
      },
      "title": "Version",
      "type": "array"
    }
  },
  "required": [
    "name",
    "uuid",
    "version",
    "status"
  ],
  "title": "InstalledAddon",
  "type": "object"
}
```

## InstalledAddons

```json
{
  "additionalProperties": false,
  "properties": {
    "behavior_packs": {
      "items": {
        "$ref": "#/$defs/InstalledAddon"
      },
      "title": "Behavior Packs",
      "type": "array"
    },
    "resource_packs": {
      "items": {
        "$ref": "#/$defs/InstalledAddon"
      },
      "title": "Resource Packs",
      "type": "array"
    }
  },
  "title": "InstalledAddons",
  "type": "object"
}
```

## JsonValue

```json
{}
```

## KickPlayersRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "actor_user_id": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Actor User Id"
    },
    "actor_username": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Actor Username"
    },
    "players": {
      "description": "List of online player gamertags to kick.",
      "items": {
        "minLength": 1,
        "pattern": ".*\\S.*",
        "type": "string"
      },
      "minItems": 1,
      "title": "Players",
      "type": "array"
    },
    "reason": {
      "anyOf": [
        {
          "maxLength": 255,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "players",
    "server_name"
  ],
  "title": "KickPlayersRequest",
  "type": "object"
}
```

## KickPlayersResponse

```json
{
  "additionalProperties": false,
  "description": "Batch response for kicking online players.",
  "properties": {
    "applied": {
      "items": {
        "type": "string"
      },
      "title": "Applied",
      "type": "array"
    },
    "failed": {
      "additionalProperties": {
        "$ref": "#/$defs/FailureInfo"
      },
      "title": "Failed",
      "type": "object"
    },
    "message": {
      "title": "Message",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "skipped": {
      "items": {
        "type": "string"
      },
      "title": "Skipped",
      "type": "array"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "partial",
        "skipped",
        "failed"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "server_name"
  ],
  "title": "KickPlayersResponse",
  "type": "object"
}
```

## KnownPlayerInfo

```json
{
  "additionalProperties": false,
  "description": "Full known or pending player directory record.",
  "properties": {
    "active_warnings": {
      "default": 0,
      "minimum": 0,
      "title": "Active Warnings",
      "type": "integer"
    },
    "alias": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Alias"
    },
    "custom": {
      "additionalProperties": {
        "$ref": "#/$defs/JsonValue"
      },
      "title": "Custom",
      "type": "object"
    },
    "first_seen_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "First Seen At"
    },
    "groups": {
      "items": {
        "$ref": "#/$defs/PlayerGroupBadge"
      },
      "title": "Groups",
      "type": "array"
    },
    "id": {
      "title": "Id",
      "type": "integer"
    },
    "is_online": {
      "default": false,
      "title": "Is Online",
      "type": "boolean"
    },
    "last_seen_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Seen At"
    },
    "last_server": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Server"
    },
    "linked_username": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Linked Username"
    },
    "name": {
      "title": "Name",
      "type": "string"
    },
    "notes": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Notes"
    },
    "online_servers": {
      "items": {
        "type": "string"
      },
      "title": "Online Servers",
      "type": "array"
    },
    "user_id": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "User Id"
    },
    "xuid": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Xuid"
    }
  },
  "required": [
    "id",
    "name"
  ],
  "title": "KnownPlayerInfo",
  "type": "object"
}
```

## LifecyclePhase

```json
{
  "description": "Lifecycle phase for an application or managed subsystem.",
  "enum": [
    "starting",
    "ready",
    "stopping",
    "stopped",
    "failed"
  ],
  "title": "LifecyclePhase",
  "type": "string"
}
```

## ListAvailableAddonsRequest

```json
{
  "additionalProperties": false,
  "properties": {},
  "title": "ListAvailableAddonsRequest",
  "type": "object"
}
```

## ListAvailableAddonsResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "files": {
      "items": {
        "type": "string"
      },
      "title": "Files",
      "type": "array"
    },
    "items": {
      "items": {
        "$ref": "#/$defs/ContentFileInfo"
      },
      "title": "Items",
      "type": "array"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "files"
  ],
  "title": "ListAvailableAddonsResponse",
  "type": "object"
}
```

## ListAvailableWorldsRequest

```json
{
  "additionalProperties": false,
  "properties": {},
  "title": "ListAvailableWorldsRequest",
  "type": "object"
}
```

## ListAvailableWorldsResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "files": {
      "items": {
        "type": "string"
      },
      "title": "Files",
      "type": "array"
    },
    "items": {
      "items": {
        "$ref": "#/$defs/ContentFileInfo"
      },
      "title": "Items",
      "type": "array"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "files"
  ],
  "title": "ListAvailableWorldsResponse",
  "type": "object"
}
```

## ListExecutionGroupsRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "limit": {
      "default": 20,
      "maximum": 100,
      "minimum": 1,
      "title": "Limit",
      "type": "integer"
    },
    "offset": {
      "default": 0,
      "minimum": 0,
      "title": "Offset",
      "type": "integer"
    },
    "schedule_id": {
      "pattern": "^[a-zA-Z0-9_.-]{1,100}$",
      "title": "Schedule Id",
      "type": "string"
    }
  },
  "required": [
    "schedule_id"
  ],
  "title": "ListExecutionGroupsRequest",
  "type": "object"
}
```

## ListExecutionGroupsResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "groups": {
      "items": {
        "$ref": "#/$defs/ExecutionGroupSummary"
      },
      "title": "Groups",
      "type": "array"
    },
    "schedule_id": {
      "title": "Schedule Id",
      "type": "string"
    }
  },
  "required": [
    "schedule_id"
  ],
  "title": "ListExecutionGroupsResponse",
  "type": "object"
}
```

## ListInstalledAddonsRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "ListInstalledAddonsRequest",
  "type": "object"
}
```

## ListInstalledAddonsResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "addons": {
      "$ref": "#/$defs/InstalledAddons"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "addons"
  ],
  "title": "ListInstalledAddonsResponse",
  "type": "object"
}
```

## ListPlayerGroupsRequest

```json
{
  "additionalProperties": false,
  "properties": {},
  "title": "ListPlayerGroupsRequest",
  "type": "object"
}
```

## ListPlayerGroupsResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "groups": {
      "items": {
        "$ref": "#/$defs/PlayerGroupInfo"
      },
      "title": "Groups",
      "type": "array"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "title": "ListPlayerGroupsResponse",
  "type": "object"
}
```

## ListSchedulesRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "server_name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Server Name"
    }
  },
  "title": "ListSchedulesRequest",
  "type": "object"
}
```

## ListSchedulesResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "host_timezone": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Host Timezone"
    },
    "schedules": {
      "items": {
        "$ref": "#/$defs/ScheduleEntry"
      },
      "title": "Schedules",
      "type": "array"
    },
    "server_time": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Server Time"
    },
    "target_adapters": {
      "additionalProperties": {
        "additionalProperties": {
          "$ref": "#/$defs/JsonValue"
        },
        "type": "object"
      },
      "title": "Target Adapters",
      "type": "object"
    },
    "task_definitions": {
      "additionalProperties": {
        "additionalProperties": {
          "$ref": "#/$defs/JsonValue"
        },
        "type": "object"
      },
      "title": "Task Definitions",
      "type": "object"
    },
    "task_types": {
      "items": {
        "type": "string"
      },
      "title": "Task Types",
      "type": "array"
    },
    "timezone_database_available": {
      "default": true,
      "title": "Timezone Database Available",
      "type": "boolean"
    },
    "timezones": {
      "items": {
        "type": "string"
      },
      "title": "Timezones",
      "type": "array"
    }
  },
  "title": "ListSchedulesResponse",
  "type": "object"
}
```

## ListSnapshotsRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "ListSnapshotsRequest",
  "type": "object"
}
```

## ListSnapshotsResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "backups": {
      "items": {
        "$ref": "#/$defs/BackupSummary"
      },
      "title": "Backups",
      "type": "array"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "backups"
  ],
  "title": "ListSnapshotsResponse",
  "type": "object"
}
```

## ListTargetOptionsRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "resource_type": {
      "maxLength": 160,
      "pattern": "^[a-zA-Z0-9_.-]+(?::[a-zA-Z0-9_.-]+)?$",
      "title": "Resource Type",
      "type": "string"
    }
  },
  "required": [
    "resource_type"
  ],
  "title": "ListTargetOptionsRequest",
  "type": "object"
}
```

## ListTargetOptionsResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "description": {
      "default": "",
      "title": "Description",
      "type": "string"
    },
    "label": {
      "title": "Label",
      "type": "string"
    },
    "options": {
      "items": {
        "$ref": "#/$defs/TargetOption"
      },
      "title": "Options",
      "type": "array"
    },
    "resource_type": {
      "title": "Resource Type",
      "type": "string"
    }
  },
  "required": [
    "resource_type",
    "label"
  ],
  "title": "ListTargetOptionsResponse",
  "type": "object"
}
```

## ListenerFailure

```json
{
  "additionalProperties": false,
  "properties": {
    "code": {
      "enum": [
        "event_listener_failed",
        "event_listener_timeout",
        "event_depth_limit",
        "event_capacity"
      ],
      "title": "Code",
      "type": "string"
    },
    "error_type": {
      "title": "Error Type",
      "type": "string"
    },
    "owner": {
      "title": "Owner",
      "type": "string"
    }
  },
  "required": [
    "owner",
    "error_type",
    "code"
  ],
  "title": "ListenerFailure",
  "type": "object"
}
```

## ListenerRecord

```json
{
  "additionalProperties": false,
  "properties": {
    "duration_ms": {
      "default": 0,
      "minimum": 0,
      "title": "Duration Ms",
      "type": "number"
    },
    "failure": {
      "anyOf": [
        {
          "$ref": "#/$defs/ListenerFailure"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "listener_name": {
      "title": "Listener Name",
      "type": "string"
    },
    "observer": {
      "title": "Observer",
      "type": "boolean"
    },
    "owner": {
      "title": "Owner",
      "type": "string"
    },
    "status": {
      "default": "running",
      "enum": [
        "running",
        "completed",
        "failed",
        "timed_out",
        "cancelled"
      ],
      "title": "Status",
      "type": "string"
    },
    "subscription_id": {
      "title": "Subscription Id",
      "type": "string"
    }
  },
  "required": [
    "subscription_id",
    "owner",
    "observer",
    "listener_name"
  ],
  "title": "ListenerRecord",
  "type": "object"
}
```

## ManageSnapshotRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "action": {
      "enum": [
        "verify",
        "pin",
        "unpin",
        "copy",
        "test_key",
        "annotate",
        "drill",
        "delete"
      ],
      "title": "Action",
      "type": "string"
    },
    "backup_id": {
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Backup Id",
      "type": "string"
    },
    "destination": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Destination"
    },
    "label": {
      "anyOf": [
        {
          "maxLength": 120,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Label"
    },
    "notes": {
      "anyOf": [
        {
          "maxLength": 2000,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Notes"
    },
    "recovery_key": {
      "anyOf": [
        {
          "format": "password",
          "type": "string",
          "writeOnly": true
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Recovery Key"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name",
    "backup_id",
    "action"
  ],
  "title": "ManageSnapshotRequest",
  "type": "object"
}
```

## ManageSnapshotResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "title": "Message",
      "type": "string"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message"
  ],
  "title": "ManageSnapshotResponse",
  "type": "object"
}
```

## MergePlayerRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "source_player_id": {
      "minimum": 1,
      "title": "Source Player Id",
      "type": "integer"
    },
    "target_player_id": {
      "minimum": 1,
      "title": "Target Player Id",
      "type": "integer"
    }
  },
  "required": [
    "target_player_id",
    "source_player_id"
  ],
  "title": "MergePlayerRequest",
  "type": "object"
}
```

## MergePlayerResponse

```json
{
  "additionalProperties": false,
  "description": "Response model for merging two duplicate player records.",
  "properties": {
    "merged_from_id": {
      "title": "Merged From Id",
      "type": "integer"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "player": {
      "$ref": "#/$defs/KnownPlayerInfo"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "merged_from_id",
    "player"
  ],
  "title": "MergePlayerResponse",
  "type": "object"
}
```

## MessagePlayersRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "maxLength": 500,
      "minLength": 1,
      "title": "Message",
      "type": "string"
    },
    "mode": {
      "default": "tell",
      "enum": [
        "tell",
        "title",
        "actionbar"
      ],
      "title": "Mode",
      "type": "string"
    },
    "players": {
      "description": "List of online player gamertags to message.",
      "items": {
        "minLength": 1,
        "pattern": ".*\\S.*",
        "type": "string"
      },
      "minItems": 1,
      "title": "Players",
      "type": "array"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "players",
    "message",
    "server_name"
  ],
  "title": "MessagePlayersRequest",
  "type": "object"
}
```

## MessagePlayersResponse

```json
{
  "additionalProperties": false,
  "description": "Batch response for messaging online players.",
  "properties": {
    "applied": {
      "items": {
        "type": "string"
      },
      "title": "Applied",
      "type": "array"
    },
    "failed": {
      "additionalProperties": {
        "$ref": "#/$defs/FailureInfo"
      },
      "title": "Failed",
      "type": "object"
    },
    "message": {
      "title": "Message",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "skipped": {
      "items": {
        "type": "string"
      },
      "title": "Skipped",
      "type": "array"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "partial",
        "skipped",
        "failed"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "server_name"
  ],
  "title": "MessagePlayersResponse",
  "type": "object"
}
```

## MetricsDiagnostics

```json
{
  "additionalProperties": false,
  "properties": {
    "attempts": {
      "default": 0,
      "title": "Attempts",
      "type": "integer"
    },
    "event_loop_lag_breaches": {
      "default": 0,
      "title": "Event Loop Lag Breaches",
      "type": "integer"
    },
    "event_loop_lag_ms": {
      "default": 0,
      "title": "Event Loop Lag Ms",
      "type": "number"
    },
    "event_loop_lag_threshold_ms": {
      "default": 100,
      "title": "Event Loop Lag Threshold Ms",
      "type": "number"
    },
    "failures": {
      "default": 0,
      "title": "Failures",
      "type": "integer"
    },
    "interval_seconds": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Interval Seconds"
    },
    "kind": {
      "const": "metrics",
      "default": "metrics",
      "title": "Kind",
      "type": "string"
    },
    "last_duration_ms": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Duration Ms"
    },
    "last_error_type": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Error Type"
    },
    "last_sample_at": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Sample At"
    },
    "missed_intervals": {
      "default": 0,
      "title": "Missed Intervals",
      "type": "integer"
    },
    "recent_max_event_loop_lag_ms": {
      "default": 0,
      "title": "Recent Max Event Loop Lag Ms",
      "type": "number"
    },
    "sample_age_seconds": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Sample Age Seconds"
    },
    "successes": {
      "default": 0,
      "title": "Successes",
      "type": "integer"
    },
    "unavailable_measurements": {
      "items": {
        "type": "string"
      },
      "title": "Unavailable Measurements",
      "type": "array"
    },
    "warming_up": {
      "default": true,
      "title": "Warming Up",
      "type": "boolean"
    }
  },
  "title": "MetricsDiagnostics",
  "type": "object"
}
```

## MetricsSample

```json
{
  "additionalProperties": false,
  "properties": {
    "app_cpu_percent": {
      "anyOf": [
        {
          "minimum": 0,
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "App Cpu Percent"
    },
    "app_ram_mb": {
      "anyOf": [
        {
          "minimum": 0,
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "App Ram Mb"
    },
    "asyncio_task_count": {
      "minimum": 0,
      "title": "Asyncio Task Count",
      "type": "integer"
    },
    "background_task_count": {
      "minimum": 0,
      "title": "Background Task Count",
      "type": "integer"
    },
    "disk_free_bytes": {
      "anyOf": [
        {
          "minimum": 0,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Disk Free Bytes"
    },
    "disk_read_kib_s": {
      "anyOf": [
        {
          "minimum": 0,
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Disk Read Kib S"
    },
    "disk_total_bytes": {
      "anyOf": [
        {
          "minimum": 0,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Disk Total Bytes"
    },
    "disk_used_percent": {
      "anyOf": [
        {
          "maximum": 100,
          "minimum": 0,
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Disk Used Percent"
    },
    "disk_write_kib_s": {
      "anyOf": [
        {
          "minimum": 0,
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Disk Write Kib S"
    },
    "epoch": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Epoch"
    },
    "loop_lag_ms": {
      "minimum": 0,
      "title": "Loop Lag Ms",
      "type": "number"
    },
    "net_rx_kib_s": {
      "anyOf": [
        {
          "minimum": 0,
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Net Rx Kib S"
    },
    "net_tx_kib_s": {
      "anyOf": [
        {
          "minimum": 0,
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Net Tx Kib S"
    },
    "revision": {
      "anyOf": [
        {
          "maximum": 9007199254740991,
          "minimum": 1,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Revision"
    },
    "servers": {
      "items": {
        "$ref": "#/$defs/ServerMetrics"
      },
      "title": "Servers",
      "type": "array"
    },
    "sys_cpu_percent": {
      "anyOf": [
        {
          "minimum": 0,
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Sys Cpu Percent"
    },
    "sys_ram_mb": {
      "anyOf": [
        {
          "minimum": 0,
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Sys Ram Mb"
    },
    "sys_ram_percent": {
      "anyOf": [
        {
          "minimum": 0,
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Sys Ram Percent"
    },
    "sys_ram_total_mb": {
      "anyOf": [
        {
          "minimum": 0,
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Sys Ram Total Mb"
    },
    "thread_count": {
      "anyOf": [
        {
          "minimum": 0,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Thread Count"
    },
    "timestamp": {
      "exclusiveMinimum": 0,
      "title": "Timestamp",
      "type": "number"
    },
    "uptime_seconds": {
      "anyOf": [
        {
          "minimum": 0,
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Uptime Seconds"
    }
  },
  "required": [
    "timestamp",
    "asyncio_task_count",
    "background_task_count",
    "loop_lag_ms"
  ],
  "title": "MetricsSample",
  "type": "object"
}
```

## MyPlayerBanInfo

```json
{
  "additionalProperties": false,
  "description": "Player-facing ban summary excluding staff identifiers and internal schedule IDs.",
  "properties": {
    "banned_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Banned At"
    },
    "expires_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Expires At"
    },
    "is_global": {
      "default": false,
      "title": "Is Global",
      "type": "boolean"
    },
    "reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason"
    },
    "server_name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Server Name"
    }
  },
  "title": "MyPlayerBanInfo",
  "type": "object"
}
```

## MyPlayerInfo

```json
{
  "additionalProperties": false,
  "description": "Player-facing profile summary excluding administrative alias, notes, and plugin custom metadata.",
  "properties": {
    "active_warnings": {
      "default": 0,
      "minimum": 0,
      "title": "Active Warnings",
      "type": "integer"
    },
    "first_seen_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "First Seen At"
    },
    "groups": {
      "items": {
        "$ref": "#/$defs/PlayerGroupBadge"
      },
      "title": "Groups",
      "type": "array"
    },
    "id": {
      "title": "Id",
      "type": "integer"
    },
    "is_online": {
      "default": false,
      "title": "Is Online",
      "type": "boolean"
    },
    "last_seen_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Seen At"
    },
    "last_server": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Server"
    },
    "linked_username": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Linked Username"
    },
    "name": {
      "title": "Name",
      "type": "string"
    },
    "online_servers": {
      "items": {
        "type": "string"
      },
      "title": "Online Servers",
      "type": "array"
    },
    "user_id": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "User Id"
    },
    "xuid": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Xuid"
    }
  },
  "required": [
    "id",
    "name"
  ],
  "title": "MyPlayerInfo",
  "type": "object"
}
```

## MyPlayerModerationEventInfo

```json
{
  "additionalProperties": false,
  "description": "Player-facing moderation event excluding staff usernames and internal resolution notes.",
  "properties": {
    "action": {
      "enum": [
        "ban",
        "unban",
        "kick",
        "warn",
        "dispute",
        "void",
        "restore"
      ],
      "title": "Action",
      "type": "string"
    },
    "created_at": {
      "title": "Created At",
      "type": "string"
    },
    "expires_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Expires At"
    },
    "id": {
      "title": "Id",
      "type": "integer"
    },
    "reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason"
    },
    "resolved_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Resolved At"
    },
    "server_name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Server Name"
    },
    "status": {
      "default": "active",
      "enum": [
        "active",
        "disputed",
        "voided"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "id",
    "action",
    "created_at"
  ],
  "title": "MyPlayerModerationEventInfo",
  "type": "object"
}
```

## MyPlayerProfile

```json
{
  "additionalProperties": false,
  "description": "Self-service player profile view for an authenticated user's linked player.",
  "properties": {
    "global_ban": {
      "anyOf": [
        {
          "$ref": "#/$defs/MyPlayerBanInfo"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "moderation_events": {
      "items": {
        "$ref": "#/$defs/MyPlayerModerationEventInfo"
      },
      "title": "Moderation Events",
      "type": "array"
    },
    "name_history": {
      "items": {
        "$ref": "#/$defs/PlayerNameHistoryEntry"
      },
      "title": "Name History",
      "type": "array"
    },
    "per_server": {
      "items": {
        "$ref": "#/$defs/PlayerServerPlaytime"
      },
      "title": "Per Server",
      "type": "array"
    },
    "player": {
      "$ref": "#/$defs/MyPlayerInfo"
    },
    "plugin_sections": {
      "items": {
        "$ref": "#/$defs/PlayerProfilePluginSection"
      },
      "title": "Plugin Sections",
      "type": "array"
    },
    "recent_sessions": {
      "items": {
        "$ref": "#/$defs/PlayerSessionInfo"
      },
      "title": "Recent Sessions",
      "type": "array"
    },
    "server_access": {
      "items": {
        "$ref": "#/$defs/MyPlayerServerAccessInfo"
      },
      "title": "Server Access",
      "type": "array"
    },
    "total_playtime_seconds": {
      "default": 0,
      "minimum": 0,
      "title": "Total Playtime Seconds",
      "type": "integer"
    },
    "total_sessions": {
      "default": 0,
      "minimum": 0,
      "title": "Total Sessions",
      "type": "integer"
    }
  },
  "required": [
    "player"
  ],
  "title": "MyPlayerProfile",
  "type": "object"
}
```

## MyPlayerServerAccessInfo

```json
{
  "additionalProperties": false,
  "description": "Player-facing per-server access summary excluding internal schedule IDs.",
  "properties": {
    "allowlisted": {
      "default": false,
      "title": "Allowlisted",
      "type": "boolean"
    },
    "ban_expires_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Ban Expires At"
    },
    "ban_reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Ban Reason"
    },
    "banned": {
      "default": false,
      "title": "Banned",
      "type": "boolean"
    },
    "ignores_player_limit": {
      "default": false,
      "title": "Ignores Player Limit",
      "type": "boolean"
    },
    "permission_level": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Permission Level"
    },
    "server_name": {
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "MyPlayerServerAccessInfo",
  "type": "object"
}
```

## OperationActivity

```json
{
  "additionalProperties": false,
  "description": "Bounded, metadata-only global activity; recent results are not durable.",
  "properties": {
    "active": {
      "items": {
        "$ref": "#/$defs/OperationSnapshot"
      },
      "title": "Active",
      "type": "array"
    },
    "active_operations": {
      "default": 0,
      "title": "Active Operations",
      "type": "integer"
    },
    "active_sequences": {
      "default": 0,
      "title": "Active Sequences",
      "type": "integer"
    },
    "active_truncated": {
      "default": false,
      "title": "Active Truncated",
      "type": "boolean"
    },
    "completed": {
      "default": 0,
      "title": "Completed",
      "type": "integer"
    },
    "history_limit": {
      "default": 0,
      "title": "History Limit",
      "type": "integer"
    },
    "recent": {
      "items": {
        "$ref": "#/$defs/OperationSnapshot"
      },
      "title": "Recent",
      "type": "array"
    },
    "recent_truncated": {
      "default": false,
      "title": "Recent Truncated",
      "type": "boolean"
    }
  },
  "title": "OperationActivity",
  "type": "object"
}
```

## OperationSnapshot

```json
{
  "additionalProperties": false,
  "description": "Immutable coordination metadata; response bodies and secrets are excluded.",
  "properties": {
    "correlation_id": {
      "title": "Correlation Id",
      "type": "string"
    },
    "finished_at": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Finished At"
    },
    "name": {
      "title": "Name",
      "type": "string"
    },
    "operation_id": {
      "title": "Operation Id",
      "type": "string"
    },
    "outcome": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Outcome"
    },
    "owner": {
      "default": "application",
      "title": "Owner",
      "type": "string"
    },
    "parent_operation_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Parent Operation Id"
    },
    "purpose": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Purpose"
    },
    "root_operation_id": {
      "title": "Root Operation Id",
      "type": "string"
    },
    "scope": {
      "default": [],
      "items": {
        "type": "string"
      },
      "title": "Scope",
      "type": "array"
    },
    "sequence_id": {
      "title": "Sequence Id",
      "type": "string"
    },
    "server_name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Server Name"
    },
    "source": {
      "default": "application",
      "title": "Source",
      "type": "string"
    },
    "stage": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Stage"
    },
    "started_at": {
      "title": "Started At",
      "type": "number"
    },
    "status": {
      "default": "running",
      "enum": [
        "running",
        "finished",
        "failed",
        "cancelled"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "operation_id",
    "sequence_id",
    "root_operation_id",
    "correlation_id",
    "name",
    "started_at"
  ],
  "title": "OperationSnapshot",
  "type": "object"
}
```

## PacketLimitAlgorithm

```json
{
  "description": "Algorithm entry in ``packetlimitconfig.json``.",
  "properties": {
    "name": {
      "const": "BucketPacketLimitAlgorithm",
      "default": "BucketPacketLimitAlgorithm",
      "title": "Name",
      "type": "string"
    },
    "params": {
      "$ref": "#/$defs/BucketPacketLimitParams"
    }
  },
  "required": [
    "params"
  ],
  "title": "PacketLimitAlgorithm",
  "type": "object"
}
```

## PacketLimitConfig

```json
{
  "description": "Structured representation of Bedrock's ``packetlimitconfig.json``.",
  "properties": {
    "defaultAlgorithm": {
      "anyOf": [
        {
          "$ref": "#/$defs/PacketLimitAlgorithm"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "limitGroups": {
      "items": {
        "$ref": "#/$defs/PacketLimitGroup"
      },
      "title": "Limitgroups",
      "type": "array"
    }
  },
  "title": "PacketLimitConfig",
  "type": "object"
}
```

## PacketLimitGroup

```json
{
  "description": "Rate limit group targeting one or more Minecraft packet IDs.",
  "properties": {
    "algorithm": {
      "$ref": "#/$defs/PacketLimitAlgorithm"
    },
    "minecraftPacketIds": {
      "description": "List of non-negative Minecraft packet IDs.",
      "items": {
        "type": "integer"
      },
      "minItems": 1,
      "title": "Minecraftpacketids",
      "type": "array"
    }
  },
  "required": [
    "minecraftPacketIds",
    "algorithm"
  ],
  "title": "PacketLimitGroup",
  "type": "object"
}
```

## PersistenceDiagnostics

```json
{
  "additionalProperties": false,
  "properties": {
    "accepting": {
      "title": "Accepting",
      "type": "boolean"
    },
    "dropped": {
      "title": "Dropped",
      "type": "integer"
    },
    "history_limit": {
      "title": "History Limit",
      "type": "integer"
    },
    "last_error_type": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Error Type"
    },
    "last_read_error_type": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Read Error Type"
    },
    "last_read_success_at": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Read Success At"
    },
    "last_success_at": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Success At"
    },
    "queue_limit": {
      "title": "Queue Limit",
      "type": "integer"
    },
    "queued": {
      "title": "Queued",
      "type": "integer"
    },
    "read_failures": {
      "default": 0,
      "title": "Read Failures",
      "type": "integer"
    },
    "retention_days": {
      "title": "Retention Days",
      "type": "integer"
    },
    "write_failures": {
      "title": "Write Failures",
      "type": "integer"
    },
    "writer_status": {
      "default": "not_started",
      "enum": [
        "not_started",
        "running",
        "failed",
        "closed"
      ],
      "title": "Writer Status",
      "type": "string"
    }
  },
  "required": [
    "queued",
    "queue_limit",
    "dropped",
    "write_failures",
    "accepting",
    "history_limit",
    "retention_days"
  ],
  "title": "PersistenceDiagnostics",
  "type": "object"
}
```

## PlanSnapshotRestoreRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "backup_id": {
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Backup Id",
      "type": "string"
    },
    "components": {
      "items": {
        "enum": [
          "server_directory",
          "world",
          "server.properties",
          "allowlist.json",
          "permissions.json",
          "script_config",
          "bsm_settings",
          "behavior_packs",
          "resource_packs",
          "development_behavior_packs",
          "development_resource_packs"
        ],
        "type": "string"
      },
      "minItems": 1,
      "title": "Components",
      "type": "array"
    },
    "recovery_key": {
      "anyOf": [
        {
          "format": "password",
          "type": "string",
          "writeOnly": true
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Recovery Key"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name",
    "backup_id",
    "components"
  ],
  "title": "PlanSnapshotRestoreRequest",
  "type": "object"
}
```

## PlanSnapshotRestoreResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "plan": {
      "$ref": "#/$defs/RestorePlan"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "plan"
  ],
  "title": "PlanSnapshotRestoreResponse",
  "type": "object"
}
```

## PlayerGroupApplyServerResult

```json
{
  "additionalProperties": false,
  "description": "Per-server outcome of applying a player group.",
  "properties": {
    "applied": {
      "items": {
        "type": "string"
      },
      "title": "Applied",
      "type": "array"
    },
    "error": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Error"
    },
    "server_name": {
      "title": "Server Name",
      "type": "string"
    },
    "skipped": {
      "items": {
        "type": "string"
      },
      "title": "Skipped",
      "type": "array"
    },
    "status": {
      "enum": [
        "success",
        "partial",
        "skipped",
        "error"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "server_name",
    "status"
  ],
  "title": "PlayerGroupApplyServerResult",
  "type": "object"
}
```

## PlayerGroupBadge

```json
{
  "additionalProperties": false,
  "description": "Compact player group badge attached to player records.",
  "properties": {
    "color": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Color"
    },
    "id": {
      "title": "Id",
      "type": "integer"
    },
    "is_public": {
      "default": false,
      "title": "Is Public",
      "type": "boolean"
    },
    "name": {
      "title": "Name",
      "type": "string"
    }
  },
  "required": [
    "id",
    "name"
  ],
  "title": "PlayerGroupBadge",
  "type": "object"
}
```

## PlayerGroupInfo

```json
{
  "additionalProperties": false,
  "description": "Managed player group record with member IDs.",
  "properties": {
    "color": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Color"
    },
    "created_at": {
      "title": "Created At",
      "type": "string"
    },
    "description": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Description"
    },
    "id": {
      "title": "Id",
      "type": "integer"
    },
    "is_public": {
      "default": false,
      "title": "Is Public",
      "type": "boolean"
    },
    "member_count": {
      "minimum": 0,
      "title": "Member Count",
      "type": "integer"
    },
    "member_ids": {
      "items": {
        "type": "integer"
      },
      "title": "Member Ids",
      "type": "array"
    },
    "name": {
      "title": "Name",
      "type": "string"
    }
  },
  "required": [
    "id",
    "name",
    "created_at",
    "member_count"
  ],
  "title": "PlayerGroupInfo",
  "type": "object"
}
```

## PlayerInfo

```json
{
  "additionalProperties": false,
  "properties": {
    "name": {
      "title": "Name",
      "type": "string"
    },
    "xuid": {
      "title": "Xuid",
      "type": "string"
    }
  },
  "required": [
    "name",
    "xuid"
  ],
  "title": "PlayerInfo",
  "type": "object"
}
```

## PlayerLeaderboardEntry

```json
{
  "additionalProperties": false,
  "description": "Ranked player entry for playtime or session count leaderboards.",
  "properties": {
    "alias": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Alias"
    },
    "last_seen_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Seen At"
    },
    "name": {
      "title": "Name",
      "type": "string"
    },
    "player_id": {
      "title": "Player Id",
      "type": "integer"
    },
    "rank": {
      "minimum": 1,
      "title": "Rank",
      "type": "integer"
    },
    "total_playtime_seconds": {
      "minimum": 0,
      "title": "Total Playtime Seconds",
      "type": "integer"
    },
    "total_sessions": {
      "minimum": 0,
      "title": "Total Sessions",
      "type": "integer"
    },
    "xuid": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Xuid"
    }
  },
  "required": [
    "rank",
    "player_id",
    "name",
    "total_playtime_seconds",
    "total_sessions"
  ],
  "title": "PlayerLeaderboardEntry",
  "type": "object"
}
```

## PlayerModerationEventInfo

```json
{
  "additionalProperties": false,
  "description": "Recorded moderation event for a player.",
  "properties": {
    "action": {
      "enum": [
        "ban",
        "unban",
        "kick",
        "warn",
        "dispute",
        "void",
        "restore"
      ],
      "title": "Action",
      "type": "string"
    },
    "actor_user_id": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Actor User Id"
    },
    "actor_username": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Actor Username"
    },
    "created_at": {
      "title": "Created At",
      "type": "string"
    },
    "expires_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Expires At"
    },
    "id": {
      "title": "Id",
      "type": "integer"
    },
    "player_id": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Player Id"
    },
    "player_name": {
      "title": "Player Name",
      "type": "string"
    },
    "reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason"
    },
    "resolution_note": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Resolution Note"
    },
    "resolved_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Resolved At"
    },
    "resolved_by": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Resolved By"
    },
    "server_name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Server Name"
    },
    "status": {
      "default": "active",
      "enum": [
        "active",
        "disputed",
        "voided"
      ],
      "title": "Status",
      "type": "string"
    },
    "xuid": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Xuid"
    }
  },
  "required": [
    "id",
    "player_name",
    "action",
    "created_at"
  ],
  "title": "PlayerModerationEventInfo",
  "type": "object"
}
```

## PlayerNameHistoryEntry

```json
{
  "additionalProperties": false,
  "description": "Previously observed gamertag for a player XUID.",
  "properties": {
    "changed_at": {
      "title": "Changed At",
      "type": "string"
    },
    "name": {
      "title": "Name",
      "type": "string"
    },
    "replaced_by": {
      "title": "Replaced By",
      "type": "string"
    }
  },
  "required": [
    "name",
    "replaced_by",
    "changed_at"
  ],
  "title": "PlayerNameHistoryEntry",
  "type": "object"
}
```

## PlayerPayload

```json
{
  "additionalProperties": false,
  "description": "Single player entry for adding or updating the global player database.",
  "properties": {
    "alias": {
      "anyOf": [
        {
          "maxLength": 80,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Alias"
    },
    "name": {
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Name",
      "type": "string"
    },
    "notes": {
      "anyOf": [
        {
          "maxLength": 2000,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Notes"
    },
    "xuid": {
      "anyOf": [
        {
          "examples": [
            "2535412345678901"
          ],
          "maxLength": 20,
          "minLength": 1,
          "pattern": "^\\d{1,20}$",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Xuid"
    }
  },
  "required": [
    "name"
  ],
  "title": "PlayerPayload",
  "type": "object"
}
```

## PlayerPermission

```json
{
  "additionalProperties": false,
  "properties": {
    "alias": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Alias"
    },
    "name": {
      "title": "Name",
      "type": "string"
    },
    "permission_level": {
      "title": "Permission Level",
      "type": "string"
    },
    "xuid": {
      "title": "Xuid",
      "type": "string"
    }
  },
  "required": [
    "xuid",
    "name",
    "permission_level"
  ],
  "title": "PlayerPermission",
  "type": "object"
}
```

## PlayerPermissionPayload

```json
{
  "additionalProperties": false,
  "description": "Represent a single player's permission entry sent from the client.",
  "properties": {
    "name": {
      "anyOf": [
        {
          "minLength": 1,
          "pattern": ".*\\S.*",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Name"
    },
    "permission": {
      "enum": [
        "visitor",
        "member",
        "operator"
      ],
      "title": "Permission",
      "type": "string"
    },
    "xuid": {
      "examples": [
        "2535412345678901"
      ],
      "maxLength": 20,
      "minLength": 1,
      "pattern": "^\\d{1,20}$",
      "title": "Xuid",
      "type": "string"
    }
  },
  "required": [
    "xuid",
    "permission"
  ],
  "title": "PlayerPermissionPayload",
  "type": "object"
}
```

## PlayerProfilePluginSection

```json
{
  "additionalProperties": false,
  "description": "Player-facing profile section contributed by an enabled plugin via ``@player_profile_provider``.",
  "properties": {
    "data": {
      "additionalProperties": {
        "$ref": "#/$defs/JsonValue"
      },
      "title": "Data",
      "type": "object"
    },
    "description": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Description"
    },
    "plugin_name": {
      "title": "Plugin Name",
      "type": "string"
    },
    "provider_name": {
      "title": "Provider Name",
      "type": "string"
    },
    "title": {
      "title": "Title",
      "type": "string"
    }
  },
  "required": [
    "plugin_name",
    "provider_name",
    "title"
  ],
  "title": "PlayerProfilePluginSection",
  "type": "object"
}
```

## PlayerScanDetails

```json
{
  "additionalProperties": false,
  "properties": {
    "actually_saved_or_updated_in_db": {
      "minimum": 0,
      "title": "Actually Saved Or Updated In Db",
      "type": "integer"
    },
    "scan_errors": {
      "items": {
        "$ref": "#/$defs/PlayerScanError"
      },
      "title": "Scan Errors",
      "type": "array"
    },
    "total_entries_in_logs": {
      "minimum": 0,
      "title": "Total Entries In Logs",
      "type": "integer"
    },
    "unique_players_submitted_for_saving": {
      "minimum": 0,
      "title": "Unique Players Submitted For Saving",
      "type": "integer"
    }
  },
  "required": [
    "total_entries_in_logs",
    "unique_players_submitted_for_saving",
    "actually_saved_or_updated_in_db"
  ],
  "title": "PlayerScanDetails",
  "type": "object"
}
```

## PlayerScanError

```json
{
  "additionalProperties": false,
  "properties": {
    "error": {
      "$ref": "#/$defs/FailureInfo"
    },
    "server": {
      "title": "Server",
      "type": "string"
    }
  },
  "required": [
    "server",
    "error"
  ],
  "title": "PlayerScanError",
  "type": "object"
}
```

## PlayerServerAccessInfo

```json
{
  "additionalProperties": false,
  "description": "Allowlist, permission, and ban summary for one player on one server.",
  "properties": {
    "allowlisted": {
      "default": false,
      "title": "Allowlisted",
      "type": "boolean"
    },
    "ban_expires_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Ban Expires At"
    },
    "ban_reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Ban Reason"
    },
    "ban_unban_schedule_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Ban Unban Schedule Id"
    },
    "banned": {
      "default": false,
      "title": "Banned",
      "type": "boolean"
    },
    "ignores_player_limit": {
      "default": false,
      "title": "Ignores Player Limit",
      "type": "boolean"
    },
    "permission_level": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Permission Level"
    },
    "server_name": {
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "PlayerServerAccessInfo",
  "type": "object"
}
```

## PlayerServerAccessUpdate

```json
{
  "additionalProperties": false,
  "description": "Per-server access mutation for a single player.",
  "properties": {
    "allowlisted": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Allowlisted"
    },
    "ban_duration_seconds": {
      "anyOf": [
        {
          "maximum": 315360000,
          "minimum": 60,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Ban Duration Seconds"
    },
    "ban_expires_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Ban Expires At"
    },
    "ban_reason": {
      "anyOf": [
        {
          "maxLength": 255,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Ban Reason"
    },
    "banned": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Banned"
    },
    "ignores_player_limit": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Ignores Player Limit"
    },
    "permission_level": {
      "anyOf": [
        {
          "enum": [
            "visitor",
            "member",
            "operator"
          ],
          "type": "string"
        },
        {
          "const": "none",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Permission Level"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "PlayerServerAccessUpdate",
  "type": "object"
}
```

## PlayerServerPlaytime

```json
{
  "additionalProperties": false,
  "description": "Per-server playtime and session summary for a player.",
  "properties": {
    "last_seen_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Seen At"
    },
    "server_name": {
      "title": "Server Name",
      "type": "string"
    },
    "session_count": {
      "minimum": 0,
      "title": "Session Count",
      "type": "integer"
    },
    "total_playtime_seconds": {
      "minimum": 0,
      "title": "Total Playtime Seconds",
      "type": "integer"
    }
  },
  "required": [
    "server_name",
    "session_count",
    "total_playtime_seconds"
  ],
  "title": "PlayerServerPlaytime",
  "type": "object"
}
```

## PlayerSessionInfo

```json
{
  "additionalProperties": false,
  "description": "Recorded player session entry on a Bedrock server.",
  "properties": {
    "connected_at": {
      "title": "Connected At",
      "type": "string"
    },
    "disconnect_reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Disconnect Reason"
    },
    "disconnected_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Disconnected At"
    },
    "duration_seconds": {
      "minimum": 0,
      "title": "Duration Seconds",
      "type": "integer"
    },
    "id": {
      "title": "Id",
      "type": "integer"
    },
    "is_active": {
      "default": false,
      "title": "Is Active",
      "type": "boolean"
    },
    "server_name": {
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "id",
    "server_name",
    "connected_at",
    "duration_seconds"
  ],
  "title": "PlayerSessionInfo",
  "type": "object"
}
```

## PluginDiagnostic

```json
{
  "additionalProperties": false,
  "properties": {
    "active_tasks": {
      "title": "Active Tasks",
      "type": "integer"
    },
    "diagnostic_providers": {
      "default": 0,
      "title": "Diagnostic Providers",
      "type": "integer"
    },
    "drain_failures": {
      "default": 0,
      "title": "Drain Failures",
      "type": "integer"
    },
    "draining": {
      "title": "Draining",
      "type": "boolean"
    },
    "generation": {
      "title": "Generation",
      "type": "integer"
    },
    "last_drain_duration_ms": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Drain Duration Ms"
    },
    "last_transition_at": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Transition At"
    },
    "listeners": {
      "default": 0,
      "title": "Listeners",
      "type": "integer"
    },
    "load_failures": {
      "default": 0,
      "title": "Load Failures",
      "type": "integer"
    },
    "managed_tasks": {
      "default": 0,
      "title": "Managed Tasks",
      "type": "integer"
    },
    "name": {
      "title": "Name",
      "type": "string"
    },
    "status": {
      "title": "Status",
      "type": "string"
    },
    "version": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Version"
    },
    "workers": {
      "default": 0,
      "title": "Workers",
      "type": "integer"
    }
  },
  "required": [
    "name",
    "status",
    "generation",
    "active_tasks",
    "draining"
  ],
  "title": "PluginDiagnostic",
  "type": "object"
}
```

## PluginInfo

```json
{
  "additionalProperties": false,
  "properties": {
    "api_compatibility": {
      "default": "unknown",
      "enum": [
        "compatible",
        "legacy_deprecated",
        "incompatible",
        "unknown"
      ],
      "title": "Api Compatibility",
      "type": "string"
    },
    "api_compatibility_message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Api Compatibility Message"
    },
    "author": {
      "default": "",
      "title": "Author",
      "type": "string"
    },
    "code_size_bytes": {
      "anyOf": [
        {
          "minimum": 0,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Code Size Bytes"
    },
    "data_size_bytes": {
      "anyOf": [
        {
          "minimum": 0,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Data Size Bytes"
    },
    "description": {
      "default": "",
      "title": "Description",
      "type": "string"
    },
    "enabled": {
      "title": "Enabled",
      "type": "boolean"
    },
    "error_message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Error Message"
    },
    "has_credentials": {
      "default": false,
      "title": "Has Credentials",
      "type": "boolean"
    },
    "has_global_settings": {
      "default": false,
      "title": "Has Global Settings",
      "type": "boolean"
    },
    "has_server_settings": {
      "default": false,
      "title": "Has Server Settings",
      "type": "boolean"
    },
    "has_settings": {
      "default": false,
      "title": "Has Settings",
      "type": "boolean"
    },
    "installed_ref": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Installed Ref"
    },
    "installed_sha256": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Installed Sha256"
    },
    "installed_source_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Installed Source Id"
    },
    "installed_source_name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Installed Source Name"
    },
    "overrides_builtin": {
      "default": false,
      "title": "Overrides Builtin",
      "type": "boolean"
    },
    "permissions": {
      "items": {
        "type": "string"
      },
      "title": "Permissions",
      "type": "array"
    },
    "plugin_api_version": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Plugin Api Version"
    },
    "plugin_type": {
      "default": "standalone",
      "enum": [
        "standalone",
        "package"
      ],
      "title": "Plugin Type",
      "type": "string"
    },
    "source": {
      "default": "user",
      "enum": [
        "builtin",
        "user"
      ],
      "title": "Source",
      "type": "string"
    },
    "status": {
      "default": "UNKNOWN",
      "title": "Status",
      "type": "string"
    },
    "version": {
      "default": "N/A",
      "title": "Version",
      "type": "string"
    }
  },
  "required": [
    "enabled"
  ],
  "title": "PluginInfo",
  "type": "object"
}
```

## PluginStorageInfo

```json
{
  "additionalProperties": false,
  "description": "Per-plugin code and data storage breakdown (including orphaned data directories).",
  "properties": {
    "code_bytes": {
      "default": 0,
      "minimum": 0,
      "title": "Code Bytes",
      "type": "integer"
    },
    "data_bytes": {
      "default": 0,
      "minimum": 0,
      "title": "Data Bytes",
      "type": "integer"
    },
    "installed": {
      "default": true,
      "title": "Installed",
      "type": "boolean"
    },
    "is_orphaned": {
      "default": false,
      "title": "Is Orphaned",
      "type": "boolean"
    },
    "plugin_name": {
      "title": "Plugin Name",
      "type": "string"
    },
    "source": {
      "default": "user",
      "enum": [
        "builtin",
        "user",
        "orphaned"
      ],
      "title": "Source",
      "type": "string"
    },
    "total_bytes": {
      "default": 0,
      "minimum": 0,
      "title": "Total Bytes",
      "type": "integer"
    }
  },
  "required": [
    "plugin_name"
  ],
  "title": "PluginStorageInfo",
  "type": "object"
}
```

## PluginValues

```json
{
  "additionalProperties": false,
  "description": "Explicit observations; string dumps and secrets are excluded.",
  "properties": {
    "health": {
      "default": "unknown",
      "enum": [
        "ok",
        "degraded",
        "unknown"
      ],
      "title": "Health",
      "type": "string"
    },
    "kind": {
      "const": "plugin_values",
      "default": "plugin_values",
      "title": "Kind",
      "type": "string"
    },
    "units": {
      "additionalProperties": {
        "enum": [
          "count",
          "seconds",
          "milliseconds",
          "bytes",
          "percent"
        ],
        "type": "string"
      },
      "maxProperties": 50,
      "title": "Units",
      "type": "object"
    },
    "values": {
      "additionalProperties": {
        "anyOf": [
          {
            "type": "number"
          },
          {
            "type": "boolean"
          },
          {
            "type": "null"
          }
        ]
      },
      "maxProperties": 50,
      "title": "Values",
      "type": "object"
    }
  },
  "required": [
    "values"
  ],
  "title": "PluginValues",
  "type": "object"
}
```

## PluginsDiagnostics

```json
{
  "additionalProperties": false,
  "properties": {
    "kind": {
      "const": "plugins",
      "default": "plugins",
      "title": "Kind",
      "type": "string"
    },
    "plugins": {
      "items": {
        "$ref": "#/$defs/PluginDiagnostic"
      },
      "title": "Plugins",
      "type": "array"
    },
    "total": {
      "default": 0,
      "title": "Total",
      "type": "integer"
    },
    "truncated": {
      "default": false,
      "title": "Truncated",
      "type": "boolean"
    }
  },
  "title": "PluginsDiagnostics",
  "type": "object"
}
```

## ProcessDiagnostic

```json
{
  "additionalProperties": false,
  "properties": {
    "ban_enforcement_available": {
      "default": false,
      "title": "Ban Enforcement Available",
      "type": "boolean"
    },
    "ban_error": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Ban Error"
    },
    "command_available": {
      "default": false,
      "title": "Command Available",
      "type": "boolean"
    },
    "cpu_percent": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Cpu Percent"
    },
    "exit_code": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Exit Code"
    },
    "exit_reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Exit Reason"
    },
    "expected_status": {
      "title": "Expected Status",
      "type": "string"
    },
    "generation": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Generation"
    },
    "healthy": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Healthy"
    },
    "in_restart_backoff": {
      "default": false,
      "title": "In Restart Backoff",
      "type": "boolean"
    },
    "last_error_type": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Error Type"
    },
    "memory_mb": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Memory Mb"
    },
    "observed_at": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Observed At"
    },
    "observed_running": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Observed Running"
    },
    "output_available": {
      "default": false,
      "title": "Output Available",
      "type": "boolean"
    },
    "output_dropped_bytes": {
      "default": 0,
      "title": "Output Dropped Bytes",
      "type": "integer"
    },
    "output_error": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Output Error"
    },
    "output_queued_bytes": {
      "default": 0,
      "title": "Output Queued Bytes",
      "type": "integer"
    },
    "output_source": {
      "default": "unknown",
      "enum": [
        "file",
        "pipe",
        "unknown"
      ],
      "title": "Output Source",
      "type": "string"
    },
    "phase": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Phase"
    },
    "pid": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Pid"
    },
    "process_owned": {
      "default": false,
      "title": "Process Owned",
      "type": "boolean"
    },
    "ready": {
      "default": false,
      "title": "Ready",
      "type": "boolean"
    },
    "recovered_untracked": {
      "default": false,
      "title": "Recovered Untracked",
      "type": "boolean"
    },
    "recovery_exhausted": {
      "default": false,
      "title": "Recovery Exhausted",
      "type": "boolean"
    },
    "restart_attempts": {
      "default": 0,
      "title": "Restart Attempts",
      "type": "integer"
    },
    "server_name": {
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name",
    "expected_status"
  ],
  "title": "ProcessDiagnostic",
  "type": "object"
}
```

## ProcessExitStatus

```json
{
  "additionalProperties": false,
  "properties": {
    "code": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Code"
    },
    "reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason"
    }
  },
  "title": "ProcessExitStatus",
  "type": "object"
}
```

## ProcessInfo

```json
{
  "additionalProperties": false,
  "properties": {
    "cpu_percent": {
      "title": "Cpu Percent",
      "type": "number"
    },
    "memory_mb": {
      "title": "Memory Mb",
      "type": "number"
    },
    "pid": {
      "title": "Pid",
      "type": "integer"
    },
    "uptime": {
      "title": "Uptime",
      "type": "string"
    }
  },
  "required": [
    "pid",
    "cpu_percent",
    "memory_mb",
    "uptime"
  ],
  "title": "ProcessInfo",
  "type": "object"
}
```

## ProcessOutputStatus

```json
{
  "additionalProperties": false,
  "properties": {
    "available": {
      "title": "Available",
      "type": "boolean"
    },
    "dropped_bytes": {
      "minimum": 0,
      "title": "Dropped Bytes",
      "type": "integer"
    },
    "error": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Error"
    },
    "queued_bytes": {
      "minimum": 0,
      "title": "Queued Bytes",
      "type": "integer"
    },
    "source": {
      "enum": [
        "file",
        "pipe",
        "unknown"
      ],
      "title": "Source",
      "type": "string"
    }
  },
  "required": [
    "source",
    "available",
    "queued_bytes",
    "dropped_bytes"
  ],
  "title": "ProcessOutputStatus",
  "type": "object"
}
```

## ProcessesDiagnostics

```json
{
  "additionalProperties": false,
  "properties": {
    "command_unavailable_count": {
      "default": 0,
      "title": "Command Unavailable Count",
      "type": "integer"
    },
    "identity_error": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Identity Error"
    },
    "kind": {
      "const": "processes",
      "default": "processes",
      "title": "Kind",
      "type": "string"
    },
    "last_monitor_at": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Monitor At"
    },
    "monitor_failures": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Monitor Failures"
    },
    "observation_available": {
      "title": "Observation Available",
      "type": "boolean"
    },
    "observed_running": {
      "title": "Observed Running",
      "type": "integer"
    },
    "pending_identities": {
      "default": 0,
      "title": "Pending Identities",
      "type": "integer"
    },
    "processes": {
      "items": {
        "$ref": "#/$defs/ProcessDiagnostic"
      },
      "title": "Processes",
      "type": "array"
    },
    "registered": {
      "title": "Registered",
      "type": "integer"
    },
    "total_cpu_percent": {
      "default": 0.0,
      "title": "Total Cpu Percent",
      "type": "number"
    },
    "total_memory_mb": {
      "default": 0.0,
      "title": "Total Memory Mb",
      "type": "number"
    },
    "truncated": {
      "default": false,
      "title": "Truncated",
      "type": "boolean"
    },
    "unhealthy_count": {
      "default": 0,
      "title": "Unhealthy Count",
      "type": "integer"
    },
    "untracked_recoveries_count": {
      "default": 0,
      "title": "Untracked Recoveries Count",
      "type": "integer"
    }
  },
  "required": [
    "registered",
    "observed_running",
    "observation_available"
  ],
  "title": "ProcessesDiagnostics",
  "type": "object"
}
```

## PruneDownloadCacheRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "download_dir": {
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Download Dir",
      "type": "string"
    },
    "keep_count": {
      "anyOf": [
        {
          "minimum": 0,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Keep Count"
    }
  },
  "required": [
    "download_dir"
  ],
  "title": "PruneDownloadCacheRequest",
  "type": "object"
}
```

## PruneDownloadCacheResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "title": "Message",
      "type": "string"
    },
    "result": {
      "$ref": "#/$defs/CleanupResult"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "skipped",
        "partial"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message"
  ],
  "title": "PruneDownloadCacheResponse",
  "type": "object"
}
```

## PruneOldBackupsRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "PruneOldBackupsRequest",
  "type": "object"
}
```

## PruneOldBackupsResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "title": "Message",
      "type": "string"
    },
    "result": {
      "$ref": "#/$defs/CleanupResult"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "skipped",
        "partial"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "server_name"
  ],
  "title": "PruneOldBackupsResponse",
  "type": "object"
}
```

## PrunePlayerModerationRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "dry_run": {
      "default": false,
      "title": "Dry Run",
      "type": "boolean"
    },
    "older_than_days": {
      "default": 0,
      "maximum": 3650,
      "minimum": 0,
      "title": "Older Than Days",
      "type": "integer"
    },
    "voided_only": {
      "default": false,
      "title": "Voided Only",
      "type": "boolean"
    }
  },
  "title": "PrunePlayerModerationRequest",
  "type": "object"
}
```

## PrunePlayerModerationResponse

```json
{
  "additionalProperties": false,
  "description": "Response model for pruning player moderation events.",
  "properties": {
    "dry_run": {
      "default": false,
      "title": "Dry Run",
      "type": "boolean"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "pruned_count": {
      "default": 0,
      "minimum": 0,
      "title": "Pruned Count",
      "type": "integer"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "title": "PrunePlayerModerationResponse",
  "type": "object"
}
```

## PublishWsEventRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "data": {
      "$ref": "#/$defs/JsonValue"
    },
    "event_name": {
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Event Name",
      "type": "string"
    }
  },
  "required": [
    "event_name",
    "data"
  ],
  "title": "PublishWsEventRequest",
  "type": "object"
}
```

## PublishWsEventResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "delivery": {
      "$ref": "#/$defs/DeliveryResult"
    },
    "message": {
      "title": "Message",
      "type": "string"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "skipped",
        "partial"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message"
  ],
  "title": "PublishWsEventResponse",
  "type": "object"
}
```

## RecentDiagnosticCounts

```json
{
  "additionalProperties": false,
  "properties": {
    "cancelled": {
      "default": 0,
      "title": "Cancelled",
      "type": "integer"
    },
    "failed": {
      "default": 0,
      "title": "Failed",
      "type": "integer"
    },
    "timeouts": {
      "default": 0,
      "title": "Timeouts",
      "type": "integer"
    }
  },
  "title": "RecentDiagnosticCounts",
  "type": "object"
}
```

## RecentDiagnosticWindow

```json
{
  "additionalProperties": false,
  "properties": {
    "bucket_seconds": {
      "const": 10,
      "default": 10,
      "title": "Bucket Seconds",
      "type": "integer"
    },
    "by_subsystem": {
      "additionalProperties": {
        "$ref": "#/$defs/RecentDiagnosticCounts"
      },
      "title": "By Subsystem",
      "type": "object"
    },
    "cancelled": {
      "default": 0,
      "title": "Cancelled",
      "type": "integer"
    },
    "failures": {
      "default": 0,
      "title": "Failures",
      "type": "integer"
    },
    "observed_since": {
      "title": "Observed Since",
      "type": "number"
    },
    "timeouts": {
      "default": 0,
      "title": "Timeouts",
      "type": "integer"
    },
    "window_seconds": {
      "const": 300,
      "default": 300,
      "title": "Window Seconds",
      "type": "integer"
    }
  },
  "required": [
    "observed_since"
  ],
  "title": "RecentDiagnosticWindow",
  "type": "object"
}
```

## RecoveryReport

```json
{
  "additionalProperties": false,
  "properties": {
    "archive_count": {
      "title": "Archive Count",
      "type": "integer"
    },
    "archives": {
      "items": {
        "$ref": "#/$defs/RecoveryReportArchive"
      },
      "title": "Archives",
      "type": "array"
    },
    "archives_omitted": {
      "title": "Archives Omitted",
      "type": "integer"
    },
    "destination_failures": {
      "title": "Destination Failures",
      "type": "integer"
    },
    "generated_at": {
      "title": "Generated At",
      "type": "string"
    },
    "last_drill": {
      "anyOf": [
        {
          "$ref": "#/$defs/RecoveryReportDrill"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "last_restore": {
      "anyOf": [
        {
          "$ref": "#/$defs/RecoveryReportOutcome"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "last_review": {
      "anyOf": [
        {
          "$ref": "#/$defs/RecoveryReportReview"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "missing_key_count": {
      "title": "Missing Key Count",
      "type": "integer"
    },
    "readiness": {
      "enum": [
        "ready",
        "attention",
        "unavailable"
      ],
      "title": "Readiness",
      "type": "string"
    },
    "recovery_pending": {
      "title": "Recovery Pending",
      "type": "boolean"
    },
    "report_version": {
      "const": 1,
      "default": 1,
      "title": "Report Version",
      "type": "integer"
    }
  },
  "required": [
    "generated_at",
    "readiness",
    "archive_count",
    "archives_omitted",
    "missing_key_count",
    "destination_failures",
    "recovery_pending",
    "archives"
  ],
  "title": "RecoveryReport",
  "type": "object"
}
```

## RecoveryReportArchive

```json
{
  "additionalProperties": false,
  "properties": {
    "archive_reference": {
      "title": "Archive Reference",
      "type": "string"
    },
    "copies_completed": {
      "title": "Copies Completed",
      "type": "integer"
    },
    "copies_failed": {
      "title": "Copies Failed",
      "type": "integer"
    },
    "encrypted": {
      "title": "Encrypted",
      "type": "boolean"
    },
    "key_available": {
      "title": "Key Available",
      "type": "boolean"
    },
    "verification_status": {
      "enum": [
        "unverified",
        "verified",
        "failed"
      ],
      "title": "Verification Status",
      "type": "string"
    },
    "verified_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Verified At"
    }
  },
  "required": [
    "archive_reference",
    "encrypted",
    "key_available",
    "verification_status",
    "copies_completed",
    "copies_failed"
  ],
  "title": "RecoveryReportArchive",
  "type": "object"
}
```

## RecoveryReportDrill

```json
{
  "additionalProperties": false,
  "properties": {
    "archive_reference": {
      "title": "Archive Reference",
      "type": "string"
    },
    "checked_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Checked At"
    },
    "checked_files": {
      "default": 0,
      "title": "Checked Files",
      "type": "integer"
    },
    "status": {
      "enum": [
        "passed",
        "failed",
        "running"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "archive_reference",
    "status"
  ],
  "title": "RecoveryReportDrill",
  "type": "object"
}
```

## RecoveryReportOutcome

```json
{
  "additionalProperties": false,
  "properties": {
    "archive_reference": {
      "title": "Archive Reference",
      "type": "string"
    },
    "cleanup_needed": {
      "default": false,
      "title": "Cleanup Needed",
      "type": "boolean"
    },
    "committed": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Committed"
    },
    "components": {
      "items": {
        "enum": [
          "server_directory",
          "world",
          "server.properties",
          "allowlist.json",
          "permissions.json",
          "script_config",
          "bsm_settings",
          "behavior_packs",
          "resource_packs",
          "development_behavior_packs",
          "development_resource_packs"
        ],
        "type": "string"
      },
      "title": "Components",
      "type": "array"
    },
    "recorded_at": {
      "title": "Recorded At",
      "type": "string"
    },
    "restart_failed": {
      "default": false,
      "title": "Restart Failed",
      "type": "boolean"
    },
    "restarted": {
      "default": false,
      "title": "Restarted",
      "type": "boolean"
    },
    "status": {
      "enum": [
        "completed",
        "failed",
        "cancelled"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "recorded_at",
    "archive_reference",
    "status",
    "components"
  ],
  "title": "RecoveryReportOutcome",
  "type": "object"
}
```

## RecoveryReportResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "report": {
      "$ref": "#/$defs/RecoveryReport"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "report"
  ],
  "title": "RecoveryReportResponse",
  "type": "object"
}
```

## RecoveryReportReview

```json
{
  "additionalProperties": false,
  "properties": {
    "archive_reference": {
      "title": "Archive Reference",
      "type": "string"
    },
    "change_counts": {
      "additionalProperties": {
        "type": "integer"
      },
      "title": "Change Counts",
      "type": "object"
    },
    "checked_files": {
      "title": "Checked Files",
      "type": "integer"
    },
    "components": {
      "items": {
        "enum": [
          "server_directory",
          "world",
          "server.properties",
          "allowlist.json",
          "permissions.json",
          "script_config",
          "bsm_settings",
          "behavior_packs",
          "resource_packs",
          "development_behavior_packs",
          "development_resource_packs"
        ],
        "type": "string"
      },
      "title": "Components",
      "type": "array"
    },
    "dry_run": {
      "title": "Dry Run",
      "type": "boolean"
    },
    "recorded_at": {
      "title": "Recorded At",
      "type": "string"
    },
    "sufficient_space": {
      "title": "Sufficient Space",
      "type": "boolean"
    },
    "volumes": {
      "items": {
        "$ref": "#/$defs/RestoreVolume"
      },
      "title": "Volumes",
      "type": "array"
    }
  },
  "required": [
    "recorded_at",
    "archive_reference",
    "components",
    "dry_run",
    "checked_files",
    "change_counts",
    "sufficient_space",
    "volumes"
  ],
  "title": "RecoveryReportReview",
  "type": "object"
}
```

## RegistryDiagnostics

```json
{
  "additionalProperties": false,
  "properties": {
    "failures": {
      "default": 0,
      "title": "Failures",
      "type": "integer"
    },
    "max_providers": {
      "title": "Max Providers",
      "type": "integer"
    },
    "max_providers_per_owner": {
      "title": "Max Providers Per Owner",
      "type": "integer"
    },
    "owner_limits_scope": {
      "const": "plugins",
      "default": "plugins",
      "title": "Owner Limits Scope",
      "type": "string"
    },
    "pending": {
      "title": "Pending",
      "type": "integer"
    },
    "pending_by_owner": {
      "additionalProperties": {
        "type": "integer"
      },
      "title": "Pending By Owner",
      "type": "object"
    },
    "registered": {
      "title": "Registered",
      "type": "integer"
    },
    "registered_by_owner": {
      "additionalProperties": {
        "type": "integer"
      },
      "title": "Registered By Owner",
      "type": "object"
    },
    "rejected": {
      "default": 0,
      "title": "Rejected",
      "type": "integer"
    },
    "timeouts": {
      "default": 0,
      "title": "Timeouts",
      "type": "integer"
    }
  },
  "required": [
    "registered",
    "pending",
    "max_providers",
    "max_providers_per_owner"
  ],
  "title": "RegistryDiagnostics",
  "type": "object"
}
```

## ReloadPacketLimitConfigRequest

```json
{
  "additionalProperties": false,
  "description": "Request model for hot-reloading ``packetlimitconfig.json`` on a running server.",
  "properties": {
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "ReloadPacketLimitConfigRequest",
  "type": "object"
}
```

## ReloadPacketLimitConfigResponse

```json
{
  "additionalProperties": false,
  "description": "Response model returned after triggering ``reloadpacketlimitconfig``.",
  "properties": {
    "message": {
      "title": "Message",
      "type": "string"
    },
    "reloaded": {
      "default": false,
      "title": "Reloaded",
      "type": "boolean"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "skipped",
        "partial"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "server_name"
  ],
  "title": "ReloadPacketLimitConfigResponse",
  "type": "object"
}
```

## RemoveFromAllowlistRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "players": {
      "description": "List of player gamertags to remove.",
      "items": {
        "minLength": 1,
        "pattern": ".*\\S.*",
        "type": "string"
      },
      "minItems": 1,
      "title": "Players",
      "type": "array"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "players",
    "server_name"
  ],
  "title": "RemoveFromAllowlistRequest",
  "type": "object"
}
```

## RemoveFromAllowlistResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "applied": {
      "items": {
        "type": "string"
      },
      "title": "Applied",
      "type": "array"
    },
    "failed": {
      "additionalProperties": {
        "$ref": "#/$defs/FailureInfo"
      },
      "title": "Failed",
      "type": "object"
    },
    "message": {
      "title": "Message",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "skipped": {
      "items": {
        "type": "string"
      },
      "title": "Skipped",
      "type": "array"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "partial",
        "skipped",
        "failed"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "server_name"
  ],
  "title": "RemoveFromAllowlistResponse",
  "type": "object"
}
```

## RemoveGlobalBanRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "actor_user_id": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Actor User Id"
    },
    "actor_username": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Actor Username"
    },
    "players": {
      "description": "List of player XUIDs to unban.",
      "items": {
        "minLength": 1,
        "pattern": ".*\\S.*",
        "type": "string"
      },
      "minItems": 1,
      "title": "Players",
      "type": "array"
    },
    "reason": {
      "anyOf": [
        {
          "maxLength": 500,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason"
    }
  },
  "required": [
    "players"
  ],
  "title": "RemoveGlobalBanRequest",
  "type": "object"
}
```

## RemoveGlobalBanResponse

```json
{
  "additionalProperties": false,
  "description": "Batch response for removing global bans.",
  "properties": {
    "applied": {
      "items": {
        "type": "string"
      },
      "title": "Applied",
      "type": "array"
    },
    "failed": {
      "additionalProperties": {
        "$ref": "#/$defs/FailureInfo"
      },
      "title": "Failed",
      "type": "object"
    },
    "message": {
      "title": "Message",
      "type": "string"
    },
    "skipped": {
      "items": {
        "type": "string"
      },
      "title": "Skipped",
      "type": "array"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "partial",
        "skipped",
        "failed"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message"
  ],
  "title": "RemoveGlobalBanResponse",
  "type": "object"
}
```

## RemovePermissionsRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "players": {
      "description": "List of player XUIDs to remove from permissions.",
      "items": {
        "minLength": 1,
        "pattern": ".*\\S.*",
        "type": "string"
      },
      "minItems": 1,
      "title": "Players",
      "type": "array"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "players",
    "server_name"
  ],
  "title": "RemovePermissionsRequest",
  "type": "object"
}
```

## RemovePermissionsResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "applied": {
      "items": {
        "type": "string"
      },
      "title": "Applied",
      "type": "array"
    },
    "failed": {
      "additionalProperties": {
        "$ref": "#/$defs/FailureInfo"
      },
      "title": "Failed",
      "type": "object"
    },
    "message": {
      "title": "Message",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "skipped": {
      "items": {
        "type": "string"
      },
      "title": "Skipped",
      "type": "array"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "partial",
        "skipped",
        "failed"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "server_name"
  ],
  "title": "RemovePermissionsResponse",
  "type": "object"
}
```

## RemovePlayersRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "player_ids": {
      "description": "List of player IDs to remove from the global player database.",
      "items": {
        "minimum": 1,
        "type": "integer"
      },
      "minItems": 1,
      "title": "Player Ids",
      "type": "array"
    }
  },
  "required": [
    "player_ids"
  ],
  "title": "RemovePlayersRequest",
  "type": "object"
}
```

## RemovePlayersResponse

```json
{
  "additionalProperties": false,
  "description": "Batch response for removing global players.",
  "properties": {
    "applied": {
      "items": {
        "type": "string"
      },
      "title": "Applied",
      "type": "array"
    },
    "failed": {
      "additionalProperties": {
        "$ref": "#/$defs/FailureInfo"
      },
      "title": "Failed",
      "type": "object"
    },
    "message": {
      "title": "Message",
      "type": "string"
    },
    "skipped": {
      "items": {
        "type": "string"
      },
      "title": "Skipped",
      "type": "array"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "partial",
        "skipped",
        "failed"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message"
  ],
  "title": "RemovePlayersResponse",
  "type": "object"
}
```

## RemoveServerBanRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "actor_user_id": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Actor User Id"
    },
    "actor_username": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Actor Username"
    },
    "players": {
      "description": "List of player XUIDs to unban.",
      "items": {
        "minLength": 1,
        "pattern": ".*\\S.*",
        "type": "string"
      },
      "minItems": 1,
      "title": "Players",
      "type": "array"
    },
    "reason": {
      "anyOf": [
        {
          "maxLength": 500,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reason"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "players",
    "server_name"
  ],
  "title": "RemoveServerBanRequest",
  "type": "object"
}
```

## RemoveServerBanResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "applied": {
      "items": {
        "type": "string"
      },
      "title": "Applied",
      "type": "array"
    },
    "failed": {
      "additionalProperties": {
        "$ref": "#/$defs/FailureInfo"
      },
      "title": "Failed",
      "type": "object"
    },
    "message": {
      "title": "Message",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "skipped": {
      "items": {
        "type": "string"
      },
      "title": "Skipped",
      "type": "array"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "partial",
        "skipped",
        "failed"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "server_name"
  ],
  "title": "RemoveServerBanResponse",
  "type": "object"
}
```

## ReorderAddonsRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "pack_type": {
      "description": "The type of the pack: 'behavior' or 'resource'.",
      "enum": [
        "behavior",
        "resource"
      ],
      "title": "Pack Type",
      "type": "string"
    },
    "restart_only_on_success": {
      "default": true,
      "description": "Only restart the server after stopping if the reorder succeeds.",
      "title": "Restart Only On Success",
      "type": "boolean"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "stop_start_server": {
      "default": false,
      "description": "Stop the server before reordering addons and restart it afterward.",
      "title": "Stop Start Server",
      "type": "boolean"
    },
    "uuids": {
      "description": "The exact list of currently active UUIDs in the new desired order.",
      "items": {
        "minLength": 1,
        "pattern": ".*\\S.*",
        "type": "string"
      },
      "title": "Uuids",
      "type": "array"
    }
  },
  "required": [
    "pack_type",
    "uuids",
    "server_name"
  ],
  "title": "ReorderAddonsRequest",
  "type": "object"
}
```

## ReorderAddonsResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "title": "Message",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "skipped",
        "partial"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "server_name"
  ],
  "title": "ReorderAddonsResponse",
  "type": "object"
}
```

## ResetWorldRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "ResetWorldRequest",
  "type": "object"
}
```

## ResetWorldResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "title": "Message",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "skipped",
        "partial"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "server_name"
  ],
  "title": "ResetWorldResponse",
  "type": "object"
}
```

## ResourceFailure

```json
{
  "additionalProperties": false,
  "properties": {
    "error": {
      "$ref": "#/$defs/FailureInfo"
    },
    "resource": {
      "title": "Resource",
      "type": "string"
    }
  },
  "required": [
    "resource",
    "error"
  ],
  "title": "ResourceFailure",
  "type": "object"
}
```

## RestartServerRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "send_message": {
      "default": true,
      "title": "Send Message",
      "type": "boolean"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "RestartServerRequest",
  "type": "object"
}
```

## RestartServerResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "title": "Message",
      "type": "string"
    },
    "outcome": {
      "enum": [
        "restarted",
        "started"
      ],
      "title": "Outcome",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "server_name",
    "outcome",
    "message"
  ],
  "title": "RestartServerResponse",
  "type": "object"
}
```

## RestoreFileChange

```json
{
  "additionalProperties": false,
  "properties": {
    "action": {
      "enum": [
        "added",
        "replaced",
        "removed"
      ],
      "title": "Action",
      "type": "string"
    },
    "component": {
      "enum": [
        "server_directory",
        "world",
        "server.properties",
        "allowlist.json",
        "permissions.json",
        "script_config",
        "bsm_settings",
        "behavior_packs",
        "resource_packs",
        "development_behavior_packs",
        "development_resource_packs"
      ],
      "title": "Component",
      "type": "string"
    },
    "path": {
      "title": "Path",
      "type": "string"
    }
  },
  "required": [
    "component",
    "path",
    "action"
  ],
  "title": "RestoreFileChange",
  "type": "object"
}
```

## RestorePlan

```json
{
  "additionalProperties": false,
  "properties": {
    "backup_id": {
      "title": "Backup Id",
      "type": "string"
    },
    "change_counts": {
      "additionalProperties": {
        "type": "integer"
      },
      "title": "Change Counts",
      "type": "object"
    },
    "changes": {
      "items": {
        "$ref": "#/$defs/RestoreFileChange"
      },
      "title": "Changes",
      "type": "array"
    },
    "changes_truncated": {
      "default": false,
      "title": "Changes Truncated",
      "type": "boolean"
    },
    "checked_files": {
      "default": 0,
      "title": "Checked Files",
      "type": "integer"
    },
    "components": {
      "items": {
        "enum": [
          "server_directory",
          "world",
          "server.properties",
          "allowlist.json",
          "permissions.json",
          "script_config",
          "bsm_settings",
          "behavior_packs",
          "resource_packs",
          "development_behavior_packs",
          "development_resource_packs"
        ],
        "type": "string"
      },
      "title": "Components",
      "type": "array"
    },
    "destinations": {
      "additionalProperties": {
        "type": "string"
      },
      "propertyNames": {
        "enum": [
          "server_directory",
          "world",
          "server.properties",
          "allowlist.json",
          "permissions.json",
          "script_config",
          "bsm_settings",
          "behavior_packs",
          "resource_packs",
          "development_behavior_packs",
          "development_resource_packs"
        ]
      },
      "title": "Destinations",
      "type": "object"
    },
    "dry_run": {
      "default": false,
      "title": "Dry Run",
      "type": "boolean"
    },
    "required_bytes": {
      "title": "Required Bytes",
      "type": "integer"
    },
    "safety_backup": {
      "default": true,
      "title": "Safety Backup",
      "type": "boolean"
    },
    "setting_changes": {
      "items": {
        "$ref": "#/$defs/RestoreValueChange"
      },
      "title": "Setting Changes",
      "type": "array"
    },
    "sufficient_space": {
      "default": true,
      "title": "Sufficient Space",
      "type": "boolean"
    },
    "token": {
      "title": "Token",
      "type": "string"
    },
    "volumes": {
      "items": {
        "$ref": "#/$defs/RestoreVolume"
      },
      "title": "Volumes",
      "type": "array"
    },
    "warnings": {
      "items": {
        "type": "string"
      },
      "title": "Warnings",
      "type": "array"
    }
  },
  "required": [
    "backup_id",
    "token",
    "components",
    "destinations",
    "warnings",
    "required_bytes"
  ],
  "title": "RestorePlan",
  "type": "object"
}
```

## RestoreRecoveryResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "recovery": {
      "$ref": "#/$defs/RestoreRecoveryState"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "recovery"
  ],
  "title": "RestoreRecoveryResponse",
  "type": "object"
}
```

## RestoreRecoveryState

```json
{
  "additionalProperties": false,
  "properties": {
    "active": {
      "title": "Active",
      "type": "boolean"
    },
    "committed": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Committed"
    },
    "error": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Error"
    }
  },
  "required": [
    "active"
  ],
  "title": "RestoreRecoveryState",
  "type": "object"
}
```

## RestoreResult

```json
{
  "additionalProperties": false,
  "properties": {
    "cleanup_warning": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Cleanup Warning"
    },
    "committed": {
      "default": true,
      "title": "Committed",
      "type": "boolean"
    },
    "restart_error": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Restart Error"
    },
    "restarted": {
      "default": false,
      "title": "Restarted",
      "type": "boolean"
    },
    "restored": {
      "items": {
        "enum": [
          "server_directory",
          "world",
          "server.properties",
          "allowlist.json",
          "permissions.json",
          "script_config",
          "bsm_settings",
          "behavior_packs",
          "resource_packs",
          "development_behavior_packs",
          "development_resource_packs"
        ],
        "type": "string"
      },
      "title": "Restored",
      "type": "array"
    },
    "safety_backup_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Safety Backup Id"
    }
  },
  "required": [
    "restored"
  ],
  "title": "RestoreResult",
  "type": "object"
}
```

## RestoreSnapshotRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "backup_id": {
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Backup Id",
      "type": "string"
    },
    "components": {
      "items": {
        "enum": [
          "server_directory",
          "world",
          "server.properties",
          "allowlist.json",
          "permissions.json",
          "script_config",
          "bsm_settings",
          "behavior_packs",
          "resource_packs",
          "development_behavior_packs",
          "development_resource_packs"
        ],
        "type": "string"
      },
      "minItems": 1,
      "title": "Components",
      "type": "array"
    },
    "recovery_key": {
      "anyOf": [
        {
          "format": "password",
          "type": "string",
          "writeOnly": true
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Recovery Key"
    },
    "restart": {
      "default": true,
      "title": "Restart",
      "type": "boolean"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "stop_running": {
      "default": true,
      "title": "Stop Running",
      "type": "boolean"
    },
    "token": {
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Token",
      "type": "string"
    }
  },
  "required": [
    "server_name",
    "backup_id",
    "components",
    "token"
  ],
  "title": "RestoreSnapshotRequest",
  "type": "object"
}
```

## RestoreSnapshotResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "title": "Message",
      "type": "string"
    },
    "result": {
      "$ref": "#/$defs/RestoreResult"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "skipped",
        "partial"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "server_name",
    "result"
  ],
  "title": "RestoreSnapshotResponse",
  "type": "object"
}
```

## RestoreValueChange

```json
{
  "additionalProperties": false,
  "properties": {
    "after": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "After"
    },
    "before": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Before"
    },
    "component": {
      "enum": [
        "server_directory",
        "world",
        "server.properties",
        "allowlist.json",
        "permissions.json",
        "script_config",
        "bsm_settings",
        "behavior_packs",
        "resource_packs",
        "development_behavior_packs",
        "development_resource_packs"
      ],
      "title": "Component",
      "type": "string"
    },
    "key": {
      "title": "Key",
      "type": "string"
    }
  },
  "required": [
    "component",
    "key",
    "before",
    "after"
  ],
  "title": "RestoreValueChange",
  "type": "object"
}
```

## RestoreVolume

```json
{
  "additionalProperties": false,
  "properties": {
    "available_bytes": {
      "title": "Available Bytes",
      "type": "integer"
    },
    "required_bytes": {
      "title": "Required Bytes",
      "type": "integer"
    },
    "roles": {
      "items": {
        "type": "string"
      },
      "title": "Roles",
      "type": "array"
    },
    "sufficient": {
      "title": "Sufficient",
      "type": "boolean"
    }
  },
  "required": [
    "roles",
    "required_bytes",
    "available_bytes",
    "sufficient"
  ],
  "title": "RestoreVolume",
  "type": "object"
}
```

## RuntimeDiagnostics

```json
{
  "additionalProperties": false,
  "properties": {
    "debug": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Debug"
    },
    "draining_workers": {
      "default": 0,
      "title": "Draining Workers",
      "type": "integer"
    },
    "hosting_mode": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Hosting Mode"
    },
    "kind": {
      "const": "runtime",
      "default": "runtime",
      "title": "Kind",
      "type": "string"
    },
    "oldest_draining_worker_seconds": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Oldest Draining Worker Seconds"
    },
    "pending_lifecycle_stages": {
      "items": {
        "type": "string"
      },
      "title": "Pending Lifecycle Stages",
      "type": "array"
    },
    "phase": {
      "title": "Phase",
      "type": "string"
    },
    "pid": {
      "title": "Pid",
      "type": "integer"
    },
    "python_version": {
      "title": "Python Version",
      "type": "string"
    },
    "queued_workers": {
      "default": 0,
      "title": "Queued Workers",
      "type": "integer"
    },
    "ready": {
      "default": false,
      "title": "Ready",
      "type": "boolean"
    },
    "reload_enabled": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Reload Enabled"
    },
    "restart_reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Restart Reason"
    },
    "restart_requested": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Restart Requested"
    },
    "restart_supported": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Restart Supported"
    },
    "running_workers": {
      "default": 0,
      "title": "Running Workers",
      "type": "integer"
    },
    "shutdown_reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Shutdown Reason"
    },
    "shutdown_requested": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Shutdown Requested"
    },
    "stage": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Stage"
    },
    "stage_elapsed_seconds": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Stage Elapsed Seconds"
    },
    "stage_started_at": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Stage Started At"
    },
    "stage_timeout_seconds": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Stage Timeout Seconds"
    },
    "uptime_seconds": {
      "title": "Uptime Seconds",
      "type": "number"
    },
    "version": {
      "title": "Version",
      "type": "string"
    }
  },
  "required": [
    "phase",
    "pid",
    "uptime_seconds",
    "version",
    "python_version"
  ],
  "title": "RuntimeDiagnostics",
  "type": "object"
}
```

## ScanAndUpdatePlayerDbRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "include_allowlist": {
      "default": true,
      "title": "Include Allowlist",
      "type": "boolean"
    }
  },
  "title": "ScanAndUpdatePlayerDbRequest",
  "type": "object"
}
```

## ScanAndUpdatePlayerDbResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "details": {
      "$ref": "#/$defs/PlayerScanDetails"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "partial"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "details"
  ],
  "title": "ScanAndUpdatePlayerDbResponse",
  "type": "object"
}
```

## ScheduleConfigurationView

```json
{
  "additionalProperties": false,
  "description": "Read saved definitions even if this host has lost their timezone data.",
  "properties": {
    "catch_up": {
      "default": true,
      "title": "Catch Up",
      "type": "boolean"
    },
    "enabled": {
      "default": true,
      "title": "Enabled",
      "type": "boolean"
    },
    "execution": {
      "$ref": "#/$defs/ExecutionPolicy"
    },
    "options": {
      "additionalProperties": {
        "$ref": "#/$defs/JsonValue"
      },
      "title": "Options",
      "type": "object"
    },
    "run_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Run At"
    },
    "schedule_kind": {
      "default": "recurring",
      "enum": [
        "recurring",
        "once"
      ],
      "title": "Schedule Kind",
      "type": "string"
    },
    "targets": {
      "anyOf": [
        {
          "additionalProperties": {
            "$ref": "#/$defs/JsonValue"
          },
          "type": "object"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Targets"
    },
    "task": {
      "maxLength": 160,
      "pattern": "^[a-zA-Z0-9_.-]+:[a-zA-Z0-9_.-]+$",
      "title": "Task",
      "type": "string"
    },
    "time": {
      "default": "03:00",
      "pattern": "^(?:[01][0-9]|2[0-3]):[0-5][0-9]$",
      "title": "Time",
      "type": "string"
    },
    "timezone": {
      "default": "UTC",
      "title": "Timezone",
      "type": "string"
    },
    "weekdays": {
      "items": {
        "type": "integer"
      },
      "maxItems": 7,
      "minItems": 1,
      "title": "Weekdays",
      "type": "array"
    }
  },
  "required": [
    "task"
  ],
  "title": "ScheduleConfigurationView",
  "type": "object"
}
```

## ScheduleEntry

```json
{
  "additionalProperties": false,
  "properties": {
    "attempts": {
      "default": 0,
      "title": "Attempts",
      "type": "integer"
    },
    "available": {
      "title": "Available",
      "type": "boolean"
    },
    "blocked_reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Blocked Reason"
    },
    "configuration": {
      "$ref": "#/$defs/ScheduleConfigurationView"
    },
    "last_error": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Error"
    },
    "last_evaluated_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Evaluated At"
    },
    "last_status": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Status"
    },
    "last_success_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Success At"
    },
    "missing_targets": {
      "items": {
        "type": "string"
      },
      "title": "Missing Targets",
      "type": "array"
    },
    "next_attempt_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Next Attempt At"
    },
    "next_run_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Next Run At"
    },
    "recent_groups": {
      "items": {
        "$ref": "#/$defs/ExecutionGroupSummary"
      },
      "title": "Recent Groups",
      "type": "array"
    },
    "retry_exhausted": {
      "default": false,
      "title": "Retry Exhausted",
      "type": "boolean"
    },
    "revision": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Revision"
    },
    "schedule_id": {
      "title": "Schedule Id",
      "type": "string"
    }
  },
  "required": [
    "schedule_id",
    "configuration",
    "available"
  ],
  "title": "ScheduleEntry",
  "type": "object"
}
```

## SendCommandRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "command": {
      "description": "The command to send to the server.",
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Command",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "command",
    "server_name"
  ],
  "title": "SendCommandRequest",
  "type": "object"
}
```

## SendCommandResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "title": "Message",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "skipped",
        "partial"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "server_name"
  ],
  "title": "SendCommandResponse",
  "type": "object"
}
```

## SendToClientRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "client_id": {
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Client Id",
      "type": "string"
    },
    "data": {
      "$ref": "#/$defs/JsonValue"
    }
  },
  "required": [
    "client_id",
    "data"
  ],
  "title": "SendToClientRequest",
  "type": "object"
}
```

## SendToClientResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "delivery": {
      "$ref": "#/$defs/DeliveryResult"
    },
    "message": {
      "title": "Message",
      "type": "string"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "skipped",
        "partial"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message"
  ],
  "title": "SendToClientResponse",
  "type": "object"
}
```

## SendToUserRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "data": {
      "$ref": "#/$defs/JsonValue"
    },
    "username": {
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Username",
      "type": "string"
    }
  },
  "required": [
    "username",
    "data"
  ],
  "title": "SendToUserRequest",
  "type": "object"
}
```

## SendToUserResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "delivery": {
      "$ref": "#/$defs/DeliveryResult"
    },
    "message": {
      "title": "Message",
      "type": "string"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "skipped",
        "partial"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message"
  ],
  "title": "SendToUserResponse",
  "type": "object"
}
```

## ServerMetrics

```json
{
  "additionalProperties": false,
  "properties": {
    "cpu_percent": {
      "anyOf": [
        {
          "minimum": 0,
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Cpu Percent"
    },
    "memory_mb": {
      "anyOf": [
        {
          "minimum": 0,
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Memory Mb"
    },
    "pid": {
      "anyOf": [
        {
          "exclusiveMinimum": 0,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Pid"
    },
    "server_name": {
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "ServerMetrics",
  "type": "object"
}
```

## ServerProcessStatus

```json
{
  "additionalProperties": false,
  "properties": {
    "bans": {
      "$ref": "#/$defs/BanEnforcementStatus"
    },
    "command_available": {
      "title": "Command Available",
      "type": "boolean"
    },
    "exit": {
      "$ref": "#/$defs/ProcessExitStatus"
    },
    "generation": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Generation"
    },
    "observed_at": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Observed At"
    },
    "output": {
      "$ref": "#/$defs/ProcessOutputStatus"
    },
    "owned": {
      "title": "Owned",
      "type": "boolean"
    },
    "phase": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Phase"
    },
    "pid": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Pid"
    },
    "ready": {
      "title": "Ready",
      "type": "boolean"
    },
    "recovered": {
      "title": "Recovered",
      "type": "boolean"
    },
    "running": {
      "title": "Running",
      "type": "boolean"
    }
  },
  "required": [
    "running",
    "ready",
    "owned",
    "recovered",
    "command_available",
    "output",
    "bans",
    "exit"
  ],
  "title": "ServerProcessStatus",
  "type": "object"
}
```

## ServerStorageBreakdown

```json
{
  "additionalProperties": false,
  "description": "Detailed disk usage breakdown for one managed server.",
  "properties": {
    "active_world_bytes": {
      "minimum": 0,
      "title": "Active World Bytes",
      "type": "integer"
    },
    "active_world_name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Active World Name"
    },
    "addons_bytes": {
      "minimum": 0,
      "title": "Addons Bytes",
      "type": "integer"
    },
    "backups_bytes": {
      "minimum": 0,
      "title": "Backups Bytes",
      "type": "integer"
    },
    "backups_count": {
      "default": 0,
      "minimum": 0,
      "title": "Backups Count",
      "type": "integer"
    },
    "cached": {
      "default": false,
      "title": "Cached",
      "type": "boolean"
    },
    "computed_at": {
      "format": "date-time",
      "title": "Computed At",
      "type": "string"
    },
    "logs_bytes": {
      "default": 0,
      "minimum": 0,
      "title": "Logs Bytes",
      "type": "integer"
    },
    "other_bytes": {
      "default": 0,
      "minimum": 0,
      "title": "Other Bytes",
      "type": "integer"
    },
    "server_name": {
      "title": "Server Name",
      "type": "string"
    },
    "total_bytes": {
      "minimum": 0,
      "title": "Total Bytes",
      "type": "integer"
    },
    "worlds": {
      "items": {
        "$ref": "#/$defs/WorldStorageInfo"
      },
      "title": "Worlds",
      "type": "array"
    },
    "worlds_total_bytes": {
      "minimum": 0,
      "title": "Worlds Total Bytes",
      "type": "integer"
    }
  },
  "required": [
    "server_name",
    "total_bytes",
    "active_world_bytes",
    "worlds_total_bytes",
    "addons_bytes",
    "backups_bytes",
    "computed_at"
  ],
  "title": "ServerStorageBreakdown",
  "type": "object"
}
```

## ServerStorageSummary

```json
{
  "additionalProperties": false,
  "description": "Summary of disk usage for one managed server.",
  "properties": {
    "active_world_bytes": {
      "minimum": 0,
      "title": "Active World Bytes",
      "type": "integer"
    },
    "active_world_name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Active World Name"
    },
    "addons_bytes": {
      "minimum": 0,
      "title": "Addons Bytes",
      "type": "integer"
    },
    "backups_bytes": {
      "minimum": 0,
      "title": "Backups Bytes",
      "type": "integer"
    },
    "backups_count": {
      "default": 0,
      "minimum": 0,
      "title": "Backups Count",
      "type": "integer"
    },
    "server_name": {
      "title": "Server Name",
      "type": "string"
    },
    "total_bytes": {
      "minimum": 0,
      "title": "Total Bytes",
      "type": "integer"
    },
    "worlds_total_bytes": {
      "minimum": 0,
      "title": "Worlds Total Bytes",
      "type": "integer"
    }
  },
  "required": [
    "server_name",
    "total_bytes",
    "active_world_bytes",
    "worlds_total_bytes",
    "addons_bytes",
    "backups_bytes"
  ],
  "title": "ServerStorageSummary",
  "type": "object"
}
```

## ServerSummary

```json
{
  "additionalProperties": false,
  "properties": {
    "command_available": {
      "default": false,
      "title": "Command Available",
      "type": "boolean"
    },
    "epoch": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Epoch"
    },
    "last_player_activity_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Player Activity At"
    },
    "name": {
      "title": "Name",
      "type": "string"
    },
    "player_count": {
      "default": 0,
      "minimum": 0,
      "title": "Player Count",
      "type": "integer"
    },
    "players": {
      "items": {
        "$ref": "#/$defs/PlayerInfo"
      },
      "title": "Players",
      "type": "array"
    },
    "players_available": {
      "default": true,
      "title": "Players Available",
      "type": "boolean"
    },
    "process_owned": {
      "default": false,
      "title": "Process Owned",
      "type": "boolean"
    },
    "revision": {
      "anyOf": [
        {
          "maximum": 9007199254740991,
          "minimum": 1,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Revision"
    },
    "status": {
      "title": "Status",
      "type": "string"
    },
    "unmanaged": {
      "default": false,
      "title": "Unmanaged",
      "type": "boolean"
    },
    "version": {
      "title": "Version",
      "type": "string"
    }
  },
  "required": [
    "name",
    "status",
    "version"
  ],
  "title": "ServerSummary",
  "type": "object"
}
```

## SetCustomGlobalSettingRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "key": {
      "description": "The dot-notation key of the setting (e.g., 'web.port').",
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Key",
      "type": "string"
    },
    "value": {
      "$ref": "#/$defs/JsonValue",
      "description": "The new value for the setting."
    }
  },
  "required": [
    "key",
    "value"
  ],
  "title": "SetCustomGlobalSettingRequest",
  "type": "object"
}
```

## SetCustomGlobalSettingResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "title": "Message",
      "type": "string"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "skipped",
        "partial"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message"
  ],
  "title": "SetCustomGlobalSettingResponse",
  "type": "object"
}
```

## SetPacketLimitConfigRequest

```json
{
  "additionalProperties": false,
  "description": "Request model for updating ``packetlimitconfig.json``.",
  "properties": {
    "config": {
      "$ref": "#/$defs/PacketLimitConfig"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name",
    "config"
  ],
  "title": "SetPacketLimitConfigRequest",
  "type": "object"
}
```

## SetPacketLimitConfigResponse

```json
{
  "additionalProperties": false,
  "description": "Response model returned after updating ``packetlimitconfig.json``.",
  "properties": {
    "config": {
      "$ref": "#/$defs/PacketLimitConfig"
    },
    "message": {
      "title": "Message",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "skipped",
        "partial"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "server_name",
    "config"
  ],
  "title": "SetPacketLimitConfigResponse",
  "type": "object"
}
```

## SetPermissionsRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "players": {
      "description": "List of player permission entries.",
      "items": {
        "$ref": "#/$defs/PlayerPermissionPayload"
      },
      "minItems": 1,
      "title": "Players",
      "type": "array"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "players",
    "server_name"
  ],
  "title": "SetPermissionsRequest",
  "type": "object"
}
```

## SetPermissionsResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "applied": {
      "items": {
        "type": "string"
      },
      "title": "Applied",
      "type": "array"
    },
    "failed": {
      "additionalProperties": {
        "$ref": "#/$defs/FailureInfo"
      },
      "title": "Failed",
      "type": "object"
    },
    "message": {
      "title": "Message",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "skipped": {
      "items": {
        "type": "string"
      },
      "title": "Skipped",
      "type": "array"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "partial",
        "skipped",
        "failed"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "server_name"
  ],
  "title": "SetPermissionsResponse",
  "type": "object"
}
```

## SetPlayerCustomValueRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "key": {
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Key",
      "type": "string"
    },
    "player_id": {
      "minimum": 1,
      "title": "Player Id",
      "type": "integer"
    },
    "value": {
      "$ref": "#/$defs/JsonValue"
    }
  },
  "required": [
    "key",
    "value",
    "player_id"
  ],
  "title": "SetPlayerCustomValueRequest",
  "type": "object"
}
```

## SetPlayerCustomValueResponse

```json
{
  "additionalProperties": false,
  "description": "Response model for writing a player custom key.",
  "properties": {
    "custom": {
      "additionalProperties": {
        "$ref": "#/$defs/JsonValue"
      },
      "title": "Custom",
      "type": "object"
    },
    "key": {
      "title": "Key",
      "type": "string"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "player_id": {
      "title": "Player Id",
      "type": "integer"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "player_id",
    "key"
  ],
  "title": "SetPlayerCustomValueResponse",
  "type": "object"
}
```

## SetPlayerGroupMembersRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "add_player_ids": {
      "anyOf": [
        {
          "items": {
            "minimum": 1,
            "type": "integer"
          },
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Add Player Ids"
    },
    "group_id": {
      "minimum": 1,
      "title": "Group Id",
      "type": "integer"
    },
    "player_ids": {
      "anyOf": [
        {
          "items": {
            "minimum": 1,
            "type": "integer"
          },
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Player Ids"
    },
    "remove_player_ids": {
      "anyOf": [
        {
          "items": {
            "minimum": 1,
            "type": "integer"
          },
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Remove Player Ids"
    }
  },
  "required": [
    "group_id"
  ],
  "title": "SetPlayerGroupMembersRequest",
  "type": "object"
}
```

## SetPlayerGroupMembersResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "group": {
      "$ref": "#/$defs/PlayerGroupInfo"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "group"
  ],
  "title": "SetPlayerGroupMembersResponse",
  "type": "object"
}
```

## SetPluginSettingRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "key": {
      "anyOf": [
        {
          "minLength": 1,
          "pattern": ".*\\S.*",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Key"
    },
    "scope": {
      "default": "plugin",
      "enum": [
        "plugin",
        "global",
        "server"
      ],
      "title": "Scope",
      "type": "string"
    },
    "server_name": {
      "anyOf": [
        {
          "examples": [
            "example"
          ],
          "minLength": 1,
          "pattern": "^[a-zA-Z0-9_-]+$",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Server Name"
    },
    "value": {
      "$ref": "#/$defs/JsonValue"
    }
  },
  "required": [
    "value"
  ],
  "title": "SetPluginSettingRequest",
  "type": "object"
}
```

## SetPluginSettingResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "title": "Message",
      "type": "string"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "skipped",
        "partial"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message"
  ],
  "title": "SetPluginSettingResponse",
  "type": "object"
}
```

## SetPropertiesRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "properties_to_update": {
      "additionalProperties": {
        "type": "string"
      },
      "title": "Properties To Update",
      "type": "object"
    },
    "restart_after_modify": {
      "default": false,
      "title": "Restart After Modify",
      "type": "boolean"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name",
    "properties_to_update"
  ],
  "title": "SetPropertiesRequest",
  "type": "object"
}
```

## SetPropertiesResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "title": "Message",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "skipped",
        "partial"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "server_name"
  ],
  "title": "SetPropertiesResponse",
  "type": "object"
}
```

## SetServerCustomValueRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "key": {
      "description": "The dot-notation key of the setting (e.g., 'settings.autoupdate').",
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Key",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "value": {
      "$ref": "#/$defs/JsonValue",
      "description": "The new value for the setting."
    }
  },
  "required": [
    "key",
    "value",
    "server_name"
  ],
  "title": "SetServerCustomValueRequest",
  "type": "object"
}
```

## SetServerCustomValueResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "title": "Message",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "skipped",
        "partial"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "server_name"
  ],
  "title": "SetServerCustomValueResponse",
  "type": "object"
}
```

## SnapshotReuseRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "components": {
      "anyOf": [
        {
          "items": {
            "enum": [
              "world",
              "server.properties",
              "allowlist.json",
              "permissions.json",
              "script_config",
              "bsm_settings",
              "behavior_packs",
              "resource_packs",
              "development_behavior_packs",
              "development_resource_packs"
            ],
            "type": "string"
          },
          "minItems": 1,
          "type": "array",
          "uniqueItems": true,
          "x-bsm-choice-labels": {
            "allowlist.json": "Allowlist",
            "behavior_packs": "Server behavior packs",
            "bsm_settings": "BSM server settings",
            "development_behavior_packs": "Development behavior packs",
            "development_resource_packs": "Development resource packs",
            "permissions.json": "Player permissions",
            "resource_packs": "Server resource packs",
            "script_config": "Script configuration",
            "server.properties": "Server properties",
            "world": "Active world (includes world packs)"
          },
          "x-bsm-default-components": [
            "world",
            "server.properties",
            "allowlist.json",
            "permissions.json",
            "script_config",
            "bsm_settings"
          ]
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Components"
    },
    "mode": {
      "anyOf": [
        {
          "enum": [
            "world",
            "selected",
            "full"
          ],
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Mode"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "SnapshotReuseRequest",
  "type": "object"
}
```

## SnapshotReuseResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "reusable": {
      "title": "Reusable",
      "type": "boolean"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "reusable"
  ],
  "title": "SnapshotReuseResponse",
  "type": "object"
}
```

## StartServerRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "StartServerRequest",
  "type": "object"
}
```

## StartServerResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "title": "Message",
      "type": "string"
    },
    "outcome": {
      "enum": [
        "started",
        "already_running"
      ],
      "title": "Outcome",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "server_name",
    "outcome",
    "message"
  ],
  "title": "StartServerResponse",
  "type": "object"
}
```

## StateDiagnostics

```json
{
  "additionalProperties": false,
  "properties": {
    "counts": {
      "additionalProperties": {
        "type": "integer"
      },
      "title": "Counts",
      "type": "object"
    },
    "epoch": {
      "title": "Epoch",
      "type": "string"
    },
    "kind": {
      "const": "state",
      "default": "state",
      "title": "Kind",
      "type": "string"
    },
    "observation_revision": {
      "title": "Observation Revision",
      "type": "integer"
    },
    "oldest_pending_age_seconds": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Oldest Pending Age Seconds"
    },
    "pending_changes": {
      "additionalProperties": {
        "type": "integer"
      },
      "title": "Pending Changes",
      "type": "object"
    }
  },
  "required": [
    "epoch",
    "observation_revision",
    "counts",
    "pending_changes"
  ],
  "title": "StateDiagnostics",
  "type": "object"
}
```

## StopServerRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "StopServerRequest",
  "type": "object"
}
```

## StopServerResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "title": "Message",
      "type": "string"
    },
    "outcome": {
      "enum": [
        "stopped",
        "already_stopped"
      ],
      "title": "Outcome",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "server_name",
    "outcome",
    "message"
  ],
  "title": "StopServerResponse",
  "type": "object"
}
```

## StorageDiagnostics

```json
{
  "additionalProperties": false,
  "description": "Owned storage write and reload telemetry without querying the database.",
  "properties": {
    "active": {
      "default": 0,
      "title": "Active",
      "type": "integer"
    },
    "attempts": {
      "default": 0,
      "title": "Attempts",
      "type": "integer"
    },
    "failures": {
      "default": 0,
      "title": "Failures",
      "type": "integer"
    },
    "kind": {
      "const": "storage",
      "default": "storage",
      "title": "Kind",
      "type": "string"
    },
    "last_duration_ms": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Duration Ms"
    },
    "last_error_type": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Error Type"
    },
    "last_reload_at": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Reload At"
    },
    "last_reload_duration_ms": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Reload Duration Ms"
    },
    "last_reload_error_type": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Reload Error Type"
    },
    "last_success_at": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Success At"
    },
    "lock_wait_ms": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Lock Wait Ms"
    },
    "lock_waiters": {
      "default": 0,
      "title": "Lock Waiters",
      "type": "integer"
    },
    "max_lock_wait_ms": {
      "default": 0,
      "title": "Max Lock Wait Ms",
      "type": "number"
    },
    "reload_active": {
      "default": false,
      "title": "Reload Active",
      "type": "boolean"
    },
    "reload_attempts": {
      "default": 0,
      "title": "Reload Attempts",
      "type": "integer"
    },
    "reload_failures": {
      "default": 0,
      "title": "Reload Failures",
      "type": "integer"
    },
    "reload_successes": {
      "default": 0,
      "title": "Reload Successes",
      "type": "integer"
    },
    "successes": {
      "default": 0,
      "title": "Successes",
      "type": "integer"
    },
    "total_lock_wait_ms": {
      "default": 0,
      "title": "Total Lock Wait Ms",
      "type": "number"
    }
  },
  "title": "StorageDiagnostics",
  "type": "object"
}
```

## Subpack

```json
{
  "additionalProperties": false,
  "properties": {
    "folder_name": {
      "title": "Folder Name",
      "type": "string"
    },
    "memory_tier": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Memory Tier"
    },
    "name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Name"
    }
  },
  "required": [
    "folder_name"
  ],
  "title": "Subpack",
  "type": "object"
}
```

## TargetExecutionEntry

```json
{
  "additionalProperties": false,
  "description": "Per-target execution state inside an :class:`ExecutionGroupDetail`.",
  "properties": {
    "attempts": {
      "default": 0,
      "title": "Attempts",
      "type": "integer"
    },
    "config_revision": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Config Revision"
    },
    "correlation_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Correlation Id"
    },
    "error": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Error"
    },
    "execution_id": {
      "title": "Execution Id",
      "type": "string"
    },
    "finished_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Finished At"
    },
    "group_id": {
      "title": "Group Id",
      "type": "string"
    },
    "idempotency_key": {
      "title": "Idempotency Key",
      "type": "string"
    },
    "next_retry_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Next Retry At"
    },
    "not_before": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Not Before"
    },
    "options_snapshot": {
      "anyOf": [
        {
          "additionalProperties": {
            "$ref": "#/$defs/JsonValue"
          },
          "type": "object"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Options Snapshot"
    },
    "retry_count": {
      "default": 0,
      "title": "Retry Count",
      "type": "integer"
    },
    "schedule_id": {
      "title": "Schedule Id",
      "type": "string"
    },
    "sequence_index": {
      "default": 0,
      "title": "Sequence Index",
      "type": "integer"
    },
    "started_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Started At"
    },
    "status": {
      "title": "Status",
      "type": "string"
    },
    "target_key": {
      "title": "Target Key",
      "type": "string"
    },
    "target_payload": {
      "anyOf": [
        {
          "additionalProperties": {
            "$ref": "#/$defs/JsonValue"
          },
          "type": "object"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Target Payload"
    },
    "task_name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Task Name"
    }
  },
  "required": [
    "execution_id",
    "group_id",
    "schedule_id",
    "target_key",
    "status",
    "idempotency_key"
  ],
  "title": "TargetExecutionEntry",
  "type": "object"
}
```

## TargetOption

```json
{
  "additionalProperties": false,
  "description": "Selectable resource item returned by a target adapter enumerator.",
  "properties": {
    "description": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Description"
    },
    "id": {
      "maxLength": 200,
      "minLength": 1,
      "title": "Id",
      "type": "string"
    },
    "label": {
      "maxLength": 200,
      "minLength": 1,
      "title": "Label",
      "type": "string"
    },
    "metadata": {
      "additionalProperties": {
        "$ref": "#/$defs/JsonValue"
      },
      "title": "Metadata",
      "type": "object"
    }
  },
  "required": [
    "id",
    "label"
  ],
  "title": "TargetOption",
  "type": "object"
}
```

## TaskDiagnostic

```json
{
  "additionalProperties": false,
  "properties": {
    "cancellation_requested": {
      "default": false,
      "title": "Cancellation Requested",
      "type": "boolean"
    },
    "correlation_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Correlation Id"
    },
    "elapsed_seconds": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Elapsed Seconds"
    },
    "error_code": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Error Code"
    },
    "id": {
      "title": "Id",
      "type": "string"
    },
    "name": {
      "default": "background_task",
      "title": "Name",
      "type": "string"
    },
    "owner": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Owner"
    },
    "progress_percent": {
      "anyOf": [
        {
          "maximum": 100,
          "minimum": 0,
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Progress Percent"
    },
    "status": {
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "id",
    "status"
  ],
  "title": "TaskDiagnostic",
  "type": "object"
}
```

## TasksDiagnostics

```json
{
  "additionalProperties": false,
  "properties": {
    "accepting": {
      "title": "Accepting",
      "type": "boolean"
    },
    "active": {
      "title": "Active",
      "type": "integer"
    },
    "capacity": {
      "default": 100,
      "title": "Capacity",
      "type": "integer"
    },
    "concurrency_limit": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Concurrency Limit"
    },
    "counts_by_status": {
      "additionalProperties": {
        "type": "integer"
      },
      "title": "Counts By Status",
      "type": "object"
    },
    "kind": {
      "const": "tasks",
      "default": "tasks",
      "title": "Kind",
      "type": "string"
    },
    "oldest_active_seconds": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Oldest Active Seconds"
    },
    "tasks": {
      "items": {
        "$ref": "#/$defs/TaskDiagnostic"
      },
      "title": "Tasks",
      "type": "array"
    }
  },
  "required": [
    "active",
    "counts_by_status",
    "accepting"
  ],
  "title": "TasksDiagnostics",
  "type": "object"
}
```

## TransferPlayersRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "host": {
      "anyOf": [
        {
          "minLength": 1,
          "pattern": ".*\\S.*",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Host"
    },
    "players": {
      "description": "List of online player gamertags to transfer.",
      "items": {
        "minLength": 1,
        "pattern": ".*\\S.*",
        "type": "string"
      },
      "minItems": 1,
      "title": "Players",
      "type": "array"
    },
    "port": {
      "anyOf": [
        {
          "maximum": 65535,
          "minimum": 1,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Port"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "target_server": {
      "anyOf": [
        {
          "examples": [
            "example"
          ],
          "minLength": 1,
          "pattern": "^[a-zA-Z0-9_-]+$",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Target Server"
    }
  },
  "required": [
    "players",
    "server_name"
  ],
  "title": "TransferPlayersRequest",
  "type": "object"
}
```

## TransferPlayersResponse

```json
{
  "additionalProperties": false,
  "description": "Batch response for transferring online players.",
  "properties": {
    "applied": {
      "items": {
        "type": "string"
      },
      "title": "Applied",
      "type": "array"
    },
    "failed": {
      "additionalProperties": {
        "$ref": "#/$defs/FailureInfo"
      },
      "title": "Failed",
      "type": "object"
    },
    "message": {
      "title": "Message",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "skipped": {
      "items": {
        "type": "string"
      },
      "title": "Skipped",
      "type": "array"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "partial",
        "skipped",
        "failed"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "server_name"
  ],
  "title": "TransferPlayersResponse",
  "type": "object"
}
```

## TransportDiagnostics

```json
{
  "additionalProperties": false,
  "properties": {
    "accepting": {
      "default": true,
      "title": "Accepting",
      "type": "boolean"
    },
    "active_sends": {
      "default": 0,
      "title": "Active Sends",
      "type": "integer"
    },
    "connected_clients": {
      "title": "Connected Clients",
      "type": "integer"
    },
    "delivery_mode": {
      "const": "direct",
      "default": "direct",
      "title": "Delivery Mode",
      "type": "string"
    },
    "disconnects_by_reason": {
      "additionalProperties": {
        "type": "integer"
      },
      "title": "Disconnects By Reason",
      "type": "object"
    },
    "dropped_messages": {
      "default": 0,
      "title": "Dropped Messages",
      "type": "integer"
    },
    "failed_sends": {
      "default": 0,
      "title": "Failed Sends",
      "type": "integer"
    },
    "high_water_mark": {
      "default": 0,
      "title": "High Water Mark",
      "type": "integer"
    },
    "kind": {
      "const": "transport",
      "default": "transport",
      "title": "Kind",
      "type": "string"
    },
    "last_send_at": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Send At"
    },
    "last_send_duration_ms": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Last Send Duration Ms"
    },
    "max_pending_per_client": {
      "default": 0,
      "title": "Max Pending Per Client",
      "type": "integer"
    },
    "pending_sends": {
      "default": 0,
      "title": "Pending Sends",
      "type": "integer"
    },
    "queue_limit_per_client": {
      "default": 64,
      "title": "Queue Limit Per Client",
      "type": "integer"
    },
    "send_timeouts": {
      "default": 0,
      "title": "Send Timeouts",
      "type": "integer"
    },
    "subscriptions": {
      "title": "Subscriptions",
      "type": "integer"
    },
    "successful_sends": {
      "default": 0,
      "title": "Successful Sends",
      "type": "integer"
    },
    "topics": {
      "title": "Topics",
      "type": "integer"
    }
  },
  "required": [
    "connected_clients",
    "subscriptions",
    "topics"
  ],
  "title": "TransportDiagnostics",
  "type": "object"
}
```

## UpdatePlayerAccessRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "actor_user_id": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Actor User Id"
    },
    "actor_username": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Actor Username"
    },
    "player_id": {
      "minimum": 1,
      "title": "Player Id",
      "type": "integer"
    },
    "servers": {
      "items": {
        "$ref": "#/$defs/PlayerServerAccessUpdate"
      },
      "minItems": 1,
      "title": "Servers",
      "type": "array"
    }
  },
  "required": [
    "servers",
    "player_id"
  ],
  "title": "UpdatePlayerAccessRequest",
  "type": "object"
}
```

## UpdatePlayerAccessResponse

```json
{
  "additionalProperties": false,
  "description": "Response model for updating one player's cross-server access matrix.",
  "properties": {
    "errors": {
      "additionalProperties": {
        "type": "string"
      },
      "title": "Errors",
      "type": "object"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "player_id": {
      "title": "Player Id",
      "type": "integer"
    },
    "servers": {
      "items": {
        "$ref": "#/$defs/PlayerServerAccessInfo"
      },
      "title": "Servers",
      "type": "array"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    },
    "updated_servers": {
      "items": {
        "type": "string"
      },
      "title": "Updated Servers",
      "type": "array"
    }
  },
  "required": [
    "player_id"
  ],
  "title": "UpdatePlayerAccessResponse",
  "type": "object"
}
```

## UpdatePlayerGroupRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "color": {
      "anyOf": [
        {
          "pattern": "^#[0-9a-fA-F]{6}$",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Color"
    },
    "description": {
      "anyOf": [
        {
          "maxLength": 500,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Description"
    },
    "group_id": {
      "minimum": 1,
      "title": "Group Id",
      "type": "integer"
    },
    "is_public": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Is Public"
    },
    "name": {
      "anyOf": [
        {
          "maxLength": 80,
          "minLength": 1,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Name"
    }
  },
  "required": [
    "group_id"
  ],
  "title": "UpdatePlayerGroupRequest",
  "type": "object"
}
```

## UpdatePlayerGroupResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "group": {
      "$ref": "#/$defs/PlayerGroupInfo"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "group"
  ],
  "title": "UpdatePlayerGroupResponse",
  "type": "object"
}
```

## UpdatePlayerModerationRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "actor_user_id": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Actor User Id"
    },
    "actor_username": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Actor Username"
    },
    "event_id": {
      "minimum": 1,
      "title": "Event Id",
      "type": "integer"
    },
    "player_id": {
      "minimum": 1,
      "title": "Player Id",
      "type": "integer"
    },
    "resolution_note": {
      "anyOf": [
        {
          "maxLength": 500,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Resolution Note"
    },
    "status": {
      "enum": [
        "active",
        "disputed",
        "voided"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "status",
    "player_id",
    "event_id"
  ],
  "title": "UpdatePlayerModerationRequest",
  "type": "object"
}
```

## UpdatePlayerModerationResponse

```json
{
  "additionalProperties": false,
  "description": "Response model for updating a moderation event's resolution status.",
  "properties": {
    "event": {
      "$ref": "#/$defs/PlayerModerationEventInfo"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "event"
  ],
  "title": "UpdatePlayerModerationResponse",
  "type": "object"
}
```

## UpdatePlayerRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "alias": {
      "anyOf": [
        {
          "maxLength": 80,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Alias"
    },
    "name": {
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Name",
      "type": "string"
    },
    "notes": {
      "anyOf": [
        {
          "maxLength": 2000,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Notes"
    },
    "player_id": {
      "minimum": 1,
      "title": "Player Id",
      "type": "integer"
    },
    "xuid": {
      "anyOf": [
        {
          "examples": [
            "2535412345678901"
          ],
          "maxLength": 20,
          "minLength": 1,
          "pattern": "^\\d{1,20}$",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Xuid"
    }
  },
  "required": [
    "name",
    "player_id"
  ],
  "title": "UpdatePlayerRequest",
  "type": "object"
}
```

## UpdatePlayerResponse

```json
{
  "additionalProperties": false,
  "description": "Response model for updating an existing player.",
  "properties": {
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "player": {
      "$ref": "#/$defs/KnownPlayerInfo"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "player"
  ],
  "title": "UpdatePlayerResponse",
  "type": "object"
}
```

## UpdateServerRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "send_message": {
      "default": true,
      "title": "Send Message",
      "type": "boolean"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    }
  },
  "required": [
    "server_name"
  ],
  "title": "UpdateServerRequest",
  "type": "object"
}
```

## UpdateServerResponse

```json
{
  "additionalProperties": false,
  "allOf": [
    {
      "if": {
        "properties": {
          "status": {
            "const": "success"
          }
        }
      },
      "then": {
        "properties": {
          "updated": {
            "not": {
              "type": "null"
            }
          }
        },
        "required": [
          "updated"
        ]
      }
    }
  ],
  "properties": {
    "message": {
      "title": "Message",
      "type": "string"
    },
    "new_version": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "New Version"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "skipped",
        "partial"
      ],
      "title": "Status",
      "type": "string"
    },
    "updated": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Updated"
    }
  },
  "required": [
    "message",
    "server_name"
  ],
  "title": "UpdateServerResponse",
  "type": "object"
}
```

## UpdateSubpackRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "pack_type": {
      "description": "The type of the pack: 'behavior' or 'resource'.",
      "enum": [
        "behavior",
        "resource"
      ],
      "title": "Pack Type",
      "type": "string"
    },
    "pack_uuid": {
      "description": "The UUID of the pack.",
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Pack Uuid",
      "type": "string"
    },
    "restart_only_on_success": {
      "default": true,
      "description": "Only restart the server after stopping if the update succeeds.",
      "title": "Restart Only On Success",
      "type": "boolean"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "stop_start_server": {
      "default": false,
      "description": "Stop the server before updating the subpack and restart it afterward.",
      "title": "Stop Start Server",
      "type": "boolean"
    },
    "subpack_name": {
      "description": "The folder name of the subpack to activate.",
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Subpack Name",
      "type": "string"
    }
  },
  "required": [
    "pack_uuid",
    "pack_type",
    "subpack_name",
    "server_name"
  ],
  "title": "UpdateSubpackRequest",
  "type": "object"
}
```

## UpdateSubpackResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "title": "Message",
      "type": "string"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "status": {
      "default": "success",
      "enum": [
        "success",
        "skipped",
        "partial"
      ],
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "message",
    "server_name"
  ],
  "title": "UpdateSubpackResponse",
  "type": "object"
}
```

## ValidatePropertyValueRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "property_name": {
      "minLength": 1,
      "pattern": ".*\\S.*",
      "title": "Property Name",
      "type": "string"
    },
    "value": {
      "title": "Value",
      "type": "string"
    }
  },
  "required": [
    "property_name",
    "value"
  ],
  "title": "ValidatePropertyValueRequest",
  "type": "object"
}
```

## ValidatePropertyValueResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    },
    "valid": {
      "title": "Valid",
      "type": "boolean"
    }
  },
  "required": [
    "valid"
  ],
  "title": "ValidatePropertyValueResponse",
  "type": "object"
}
```

## WaitForServerLogRequest

```json
{
  "additionalProperties": false,
  "properties": {
    "after_sequence": {
      "anyOf": [
        {
          "minimum": 0,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "After Sequence"
    },
    "exact": {
      "default": false,
      "title": "Exact",
      "type": "boolean"
    },
    "generation": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Generation"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "text": {
      "maxLength": 4096,
      "minLength": 1,
      "title": "Text",
      "type": "string"
    },
    "timeout": {
      "default": 30,
      "exclusiveMinimum": 0,
      "maximum": 300,
      "title": "Timeout",
      "type": "number"
    }
  },
  "required": [
    "server_name",
    "text"
  ],
  "title": "WaitForServerLogRequest",
  "type": "object"
}
```

## WaitForServerLogResponse

```json
{
  "additionalProperties": false,
  "properties": {
    "generation": {
      "title": "Generation",
      "type": "string"
    },
    "line": {
      "title": "Line",
      "type": "string"
    },
    "message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Message"
    },
    "sequence": {
      "title": "Sequence",
      "type": "integer"
    },
    "server_name": {
      "examples": [
        "example"
      ],
      "minLength": 1,
      "pattern": "^[a-zA-Z0-9_-]+$",
      "title": "Server Name",
      "type": "string"
    },
    "status": {
      "const": "success",
      "default": "success",
      "title": "Status",
      "type": "string"
    }
  },
  "required": [
    "server_name",
    "generation",
    "sequence",
    "line"
  ],
  "title": "WaitForServerLogResponse",
  "type": "object"
}
```

## WorldStorageInfo

```json
{
  "additionalProperties": false,
  "description": "Disk usage breakdown for a single world folder inside a server.",
  "properties": {
    "behavior_packs_bytes": {
      "minimum": 0,
      "title": "Behavior Packs Bytes",
      "type": "integer"
    },
    "db_size_bytes": {
      "minimum": 0,
      "title": "Db Size Bytes",
      "type": "integer"
    },
    "is_active": {
      "default": false,
      "title": "Is Active",
      "type": "boolean"
    },
    "name": {
      "title": "Name",
      "type": "string"
    },
    "resource_packs_bytes": {
      "minimum": 0,
      "title": "Resource Packs Bytes",
      "type": "integer"
    },
    "size_bytes": {
      "minimum": 0,
      "title": "Size Bytes",
      "type": "integer"
    }
  },
  "required": [
    "name",
    "size_bytes",
    "db_size_bytes",
    "behavior_packs_bytes",
    "resource_packs_bytes"
  ],
  "title": "WorldStorageInfo",
  "type": "object"
}
```
