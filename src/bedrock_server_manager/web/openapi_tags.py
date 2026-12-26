"""Ordered groups for the public core HTTP contract."""

OPENAPI_TAGS = [
    {"name": name, "description": description}
    for name, description in (
        ("Application", "Application information, health, and performance metrics."),
        ("Application Setup", "Initial application setup."),
        ("Application Settings", "Global configuration and lifecycle limits."),
        ("Authentication", "Sign in, reauthenticate, and sign out."),
        ("Registration", "Registration tokens and account creation."),
        ("Account Management", "Your profile, password, and appearance preferences."),
        (
            "Access Management",
            "Effective access, integration credentials, and server grants.",
        ),
        (
            "Account Security",
            "Login sessions, recent verification, MFA, and remembered devices.",
        ),
        ("Scheduler", "Scheduled work and run history."),
        ("Diagnostics", "Sanitized application observations and support reports."),
        ("Application Events", "Event catalog and activity diagnostics."),
        ("User Management", "Administrative account and role management."),
        (
            "Server Management",
            "Discover, validate, install, update, and delete servers.",
        ),
        (
            "Server Processes",
            "Server status, resources, process control, and commands.",
        ),
        ("Server Settings", "Per-server application configuration."),
        ("Server Properties", "Bedrock server.properties configuration."),
        ("Server Access", "Server allowlists, player permissions, and bans."),
        ("Player Management", "Discover and manage the global player directory."),
        ("World Management", "Install, export, and reset server worlds."),
        ("Addon Management", "Install and configure server addons."),
        (
            "Content Management",
            "Upload, download, and manage world and addon content archives.",
        ),
        ("Backup & Restore", "Create, list, prune, and restore server backups."),
        (
            "Credentials",
            "Host encryption and signing keys and declarative plugin credentials.",
        ),
        ("Downloads", "Downloaded Bedrock versions and cleanup."),
        ("Plugin Management", "Plugin discovery, configuration, events, and reloads."),
        (
            "BSM Marketplace",
            "Marketplace sources, catalog discovery, and plugin/theme installations.",
        ),
        ("Runtime", "Hosting runtime status and graceful shutdown."),
        ("Background Tasks", "Managed operations and their outcomes."),
        ("Logs", "Application and server log history."),
        ("Audit Logs", "Administrative audit history."),
        ("Appearance", "Available themes and panorama backgrounds."),
    )
]
