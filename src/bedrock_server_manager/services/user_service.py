# src/bedrock_server_manager/services/user_service.py
"""
Service managing user domain state mutations and user account operations.
"""

import time
from typing import TYPE_CHECKING, Awaitable, Callable, Literal

from pydantic import JsonValue, TypeAdapter, ValidationError
from sqlalchemy.exc import IntegrityError

from ..error import IncompleteOperationError, StorageError, UserInputError
from ..failures import classify_failure
from ..models.common import CommittedMutationResult, NewPassword
from ..state.models import UserInfoState
from ..state.updates import AccountPatch, UserUpdate

if TYPE_CHECKING:
    from ..db.storage import Storage
    from ..state.app_state import AppState


class UserService:
    """Handle domain logic and mutations for user state."""

    def __init__(
        self,
        state: "AppState",
        storage: "Storage",
        revoke_connections: Callable[[str], Awaitable[None]] | None = None,
        credentials_changed: Callable[[str], Awaitable[None]] | None = None,
        security_event: Callable[[str, str], Awaitable[None]] | None = None,
    ):
        self.state = state
        self.storage = storage
        self.revoke_connections = revoke_connections
        self.credentials_changed = credentials_changed
        self.security_event = security_event

    async def list_users(self) -> list[UserInfoState]:
        """Return all users from persistent storage."""
        async with self.storage.transaction() as session:
            return await self.storage.user_repo.get_all_users(session)

    @staticmethod
    def _validate_new_password(new_password: str) -> str:
        try:
            return (
                TypeAdapter(NewPassword)
                .validate_python(new_password)
                .get_secret_value()
            )
        except ValidationError:
            raise UserInputError(
                "Use a less common passphrase of at least 8 characters (up to 1024 UTF-8 bytes)."
            ) from None

    async def _commit_password_update(
        self,
        *,
        user_id: int,
        owner_id: str,
        revision: int,
        previous_hash: str,
        is_active: bool,
        new_password: str,
        event_name: str,
        keep_session_id: str | None = None,
    ) -> None:
        from sqlalchemy import update

        from ..db.models import LoginSession, User
        from ..web.auth import get_password_hash_async
        from .session_service import SessionService

        hashed_pwd = await get_password_hash_async(new_password)
        async with self.storage.transaction() as session:
            changed = await session.execute(
                update(User)
                .where(
                    User.id == user_id,
                    User.access_id == owner_id,
                    User.auth_revision == revision,
                    User.hashed_password == previous_hash,
                    User.is_active == is_active,
                )
                .values(
                    hashed_password=hashed_pwd, auth_revision=User.auth_revision + 1
                )
            )
            if getattr(changed, "rowcount", None) != 1:
                raise UserInputError("Account credentials changed; try again")
            query = update(LoginSession).where(
                LoginSession.owner_id == owner_id,
                LoginSession.revoked_at.is_(None),
            )
            if keep_session_id:
                query = query.where(LoginSession.id != keep_session_id)
            await session.execute(query.values(revoked_at=int(time.time())))
            SessionService.add_event(session, owner_id, event_name)
        if self.credentials_changed:
            await self.credentials_changed(owner_id)
        if self.security_event:
            await self.security_event(owner_id, event_name)

    async def change_password(
        self,
        username: str,
        current_password: str,
        new_password: str,
        *,
        keep_session_id: str | None = None,
    ) -> bool:
        """Verify current password and update hashed password for a user."""
        new_password = self._validate_new_password(new_password)
        from ..web.auth import verify_password_async

        async with self.storage.transaction() as session:
            db_user = await self.storage.user_repo.get_user_by_username(
                session, username
            )
            if db_user is None or not db_user.is_active:
                return False
            user_id, owner_id, revision, previous_hash = (
                db_user.id,
                db_user.access_id,
                db_user.auth_revision,
                str(db_user.hashed_password),
            )
        if not await verify_password_async(current_password, previous_hash):
            raise UserInputError("Incorrect current password.")
        await self._commit_password_update(
            user_id=user_id,
            owner_id=owner_id,
            revision=revision,
            previous_hash=previous_hash,
            is_active=True,
            new_password=new_password,
            event_name="password_changed",
            keep_session_id=keep_session_id,
        )
        return True

    async def reset_password(self, username: str, new_password: str) -> bool:
        """Reset hashed password for a user without verifying old password."""
        async with self.storage.transaction() as session:
            user = await self.storage.user_repo.get_user_by_username(session, username)
            if user is None:
                return False
            user_id, owner_id, revision, previous_hash, active = (
                user.id,
                user.access_id,
                user.auth_revision,
                str(user.hashed_password),
                user.is_active,
            )
        new_password = self._validate_new_password(new_password)
        await self._commit_password_update(
            user_id=user_id,
            owner_id=owner_id,
            revision=revision,
            previous_hash=previous_hash,
            is_active=bool(active),
            new_password=new_password,
            event_name="password_reset",
        )
        return True

    async def create_registration_token(
        self,
        role: str,
        ttl_seconds: int = 86400,
        *,
        permission_mode: Literal["role", "custom"] | None = None,
        permissions: list[str] | None = None,
    ) -> str:
        """Generate and persist a new registration token."""
        import secrets

        if ttl_seconds <= 0:
            raise UserInputError("Registration token TTL must be positive.")
        if role not in {"admin", "moderator", "user"}:
            raise UserInputError(f"Invalid role '{role}'.")
        token = secrets.token_urlsafe(32)
        expires = int(time.time()) + ttl_seconds
        async with self.storage.transaction() as session:
            await self.storage.user_repo.create_registration_token(
                session,
                token=token,
                role=role,
                expires=expires,
                permission_mode=permission_mode,
                permissions=permissions,
            )
        return token

    async def validate_registration_token(self, token: str) -> bool:
        """Return True if a registration token exists and has not expired."""
        async with self.storage.transaction() as session:
            registration_token = await self.storage.user_repo.get_registration_token(
                session, token
            )
            return bool(
                registration_token
                and registration_token.expires is not None
                and registration_token.expires > int(time.time())
            )

    async def update_account(
        self,
        *,
        action: Literal["delete", "disable", "enable", "role", "theme", "profile"],
        user_id: int | None = None,
        username: str | None = None,
        values: AccountPatch | None = None,
        actor_id: int | None = None,
    ) -> UserInfoState | None:
        """Commit an account mutation and its audit entry before publishing state."""
        patch_request = (
            AccountPatch.model_validate(values)
            if values is not None
            else AccountPatch()
        )
        allowed = {
            "delete": set(),
            "disable": set(),
            "enable": set(),
            "role": {"role"},
            "theme": {"theme"},
            "profile": {"full_name", "email"},
        }
        if patch_request.model_fields_set - allowed[action]:
            raise UserInputError("Patch fields do not match the account action.")
        if action in {"role", "theme"} and getattr(patch_request, action) is None:
            raise UserInputError(f"Account {action} is required.")
        async with self.storage.write_lock:
            async with self.storage.db.session_manager() as session:
                user = (
                    await self.storage.user_repo.get_user_by_id(session, user_id)
                    if user_id is not None
                    else await self.storage.user_repo.get_user_by_username(
                        session, username or ""
                    )
                )
                if user is None:
                    return None
                name = user.username
                if name is None:
                    raise UserInputError("Account has no username.")
            async with self.state.users.get_lock(name):
                async with self.storage.transaction() as session:
                    user = await self.storage.user_repo.get_user_by_username(
                        session, name
                    )
                    if user is None:
                        return None
                    update = UserUpdate.model_validate(
                        {
                            "username": name,
                            **patch_request.model_dump(exclude_unset=True),
                        }
                    )
                    patch = update.model_dump(
                        exclude_unset=True, exclude={"username", "id"}
                    )
                    if action == "disable":
                        patch["is_active"] = False
                    elif action == "enable":
                        patch["is_active"] = True
                    removes_admin = action in {"delete", "disable"} or (
                        action == "role" and patch.get("role") != "admin"
                    )
                    if user.role == "admin" and user.is_active and removes_admin:
                        from sqlalchemy import select as sql_select

                        from ..db.models import AccountPermissions
                        from ..db.models import User as DbUser
                        from ..permissions import Permission

                        other_admins = (
                            await session.execute(
                                sql_select(DbUser, AccountPermissions)
                                .outerjoin(
                                    AccountPermissions,
                                    AccountPermissions.owner_id == DbUser.access_id,
                                )
                                .where(
                                    DbUser.role == "admin",
                                    DbUser.is_active.is_(True),
                                    DbUser.id != user.id,
                                )
                            )
                        ).all()
                        required_admin = {
                            Permission.USERS_MANAGE,
                            Permission.ACCESS_MANAGE,
                        }
                        has_remaining_full_admin = any(
                            custom_row is None
                            or custom_row.mode != "custom"
                            or required_admin <= set(custom_row.permissions or ())
                            for _, custom_row in other_admins
                        )
                        if not has_remaining_full_admin:
                            verb = {
                                "delete": "delete",
                                "disable": "disable",
                                "role": "change the role of",
                            }[action]
                            raise UserInputError(
                                f"Cannot {verb} the last active admin."
                            )
                    details: dict[str, JsonValue] = {
                        "user_id": user.id,
                        "username": name,
                    }
                    if action == "role":
                        details.update(original_role=user.role, new_role=patch["role"])
                    for field, value in patch.items():
                        setattr(user, field, value)
                    if action in {"disable", "enable", "role"}:
                        from sqlalchemy import delete as sql_delete
                        from sqlalchemy import update as sql_update

                        from ..db.models import (
                            AccessRevision,
                            AccountPermissions,
                            IntegrationToken,
                            LoginSession,
                        )

                        now = int(time.time())
                        user.auth_revision += 1
                        if action == "role":
                            await session.execute(
                                sql_delete(AccountPermissions).where(
                                    AccountPermissions.owner_id == user.access_id
                                )
                            )
                            rev_res = await session.execute(
                                sql_update(AccessRevision)
                                .where(AccessRevision.id == 1)
                                .values(revision=AccessRevision.revision + 1)
                            )
                            if getattr(rev_res, "rowcount", 0) == 0:
                                session.add(AccessRevision(id=1, revision=1))
                        await session.execute(
                            sql_update(LoginSession)
                            .where(
                                LoginSession.owner_id == user.access_id,
                                LoginSession.revoked_at.is_(None),
                            )
                            .values(revoked_at=now, verified_at=0)
                        )
                        if action == "disable":
                            await session.execute(
                                sql_update(IntegrationToken)
                                .where(
                                    IntegrationToken.owner_id == user.access_id,
                                    IntegrationToken.revoked_at.is_(None),
                                )
                                .values(revoked_at=now)
                            )
                    if action in {"disable", "enable", "role"}:
                        from .session_service import SessionService

                        SessionService.add_event(
                            session,
                            user.access_id,
                            {
                                "disable": "account_disabled",
                                "enable": "account_enabled",
                                "role": "role_changed",
                            }[action],
                        )
                    record = UserInfoState.model_validate(user, from_attributes=True)
                    if actor_id is not None:
                        await self.storage.audit_log_repo.create_audit_log(
                            session,
                            actor_id,
                            (
                                "update_user_role"
                                if action == "role"
                                else action + "_user"
                            ),
                            details,
                        )
                    if action == "delete":
                        await self.storage.user_repo.delete_user(session, user)
                # No live state changes until both account and audit commit.
                if action == "delete":
                    self.state.users.remove(name)
                else:
                    cached = self.state.users.get(name)
                    dirty = name in self.state.users.dirty_users
                    if cached is not None and dirty:
                        data = cached.model_dump()
                        data.update(patch)
                        data["id"] = record.id
                        record = UserInfoState.model_validate(data)
                        self.state.users.set(record)
                    else:
                        self.state.users.publish(record)
        if action in {"disable", "enable", "role"} and self.security_event:
            await self.security_event(
                user.access_id,
                {
                    "disable": "account_disabled",
                    "enable": "account_enabled",
                    "role": "role_changed",
                }[action],
            )
        if (
            action in {"delete", "disable", "role"}
            and self.revoke_connections is not None
        ):
            try:
                await self.revoke_connections(name)
            except Exception as error:
                raise IncompleteOperationError(
                    "Account mutation committed, but connection revocation failed.",
                    CommittedMutationResult(
                        action=action,
                        resource=name,
                        recovery_error=classify_failure(error).error,
                    ),
                ) from error
        return record

    async def create_account(
        self,
        username: str,
        hashed_password: str,
        *,
        token: str | None = None,
        first_admin: bool = False,
    ) -> UserInfoState | None:
        """Consume registration and publish the new account only after commit."""
        try:
            async with self.storage.write_lock:
                async with self.state.users.get_lock(username):
                    async with self.storage.transaction() as session:
                        registration = None
                        role: str | None
                        if first_admin:
                            if await self.storage.user_repo.count_admins(session):
                                raise UserInputError(
                                    "Application has already been set up."
                                )
                            role = "admin"
                        else:
                            registration = await self.storage.user_repo.get_registration_token_for_update(
                                session, token or ""
                            )
                            if (
                                registration is None
                                or registration.expires is None
                                or registration.expires <= int(time.time())
                            ):
                                return None
                            role = registration.role
                        candidate = UserInfoState.model_validate(
                            {"username": username, "role": role}
                        )
                        user = await self.storage.user_repo.create_user(
                            session, username, hashed_password, candidate.role
                        )
                        await session.flush()
                        if (
                            registration is not None
                            and registration.permission_mode == "custom"
                        ):
                            from sqlalchemy import update as sql_update

                            from ..db.models import AccessRevision, AccountPermissions

                            session.add(
                                AccountPermissions(
                                    owner_id=user.access_id,
                                    mode="custom",
                                    permissions=list(registration.permissions or []),
                                )
                            )
                            rev_res = await session.execute(
                                sql_update(AccessRevision)
                                .where(AccessRevision.id == 1)
                                .values(revision=AccessRevision.revision + 1)
                            )
                            if getattr(rev_res, "rowcount", 0) == 0:
                                session.add(AccessRevision(id=1, revision=1))
                        record = UserInfoState.model_validate(
                            user, from_attributes=True
                        )
                        if registration is not None:
                            await self.storage.user_repo.delete_registration_token(
                                session, registration
                            )
                    self.state.users.publish(record)
                    return record
        except StorageError as error:
            if isinstance(error.__cause__, IntegrityError):
                raise UserInputError(
                    "Username already exists. Please choose a different one."
                ) from error
            raise
