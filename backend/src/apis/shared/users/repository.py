"""DynamoDB repository for user management."""

from datetime import datetime, timezone
from typing import Optional, List, Tuple
import boto3
from botocore.exceptions import ClientError
import asyncio
import logging
import os

from .models import UserProfile, UserListItem, UserStatus

logger = logging.getLogger(__name__)


def _heal_iso(value: str) -> str:
    """Repair legacy ``…+00:00Z`` timestamps persisted before the sync fix.

    Rows written by the old ``isoformat() + "Z"`` code carry both an offset and
    a ``Z``, which is invalid ISO 8601 and parses to ``Invalid Date`` in strict
    engines (Safari). ``last_login_at`` self-heals on next login, but
    ``created_at`` is preserved forever — so normalize on read to a single
    trailing ``Z`` (a no-op for already-valid values).
    """
    return value.replace("+00:00Z", "Z") if value else value


_EPOCH = datetime.min.replace(tzinfo=timezone.utc)


def _login_instant(profile: UserProfile) -> datetime:
    """``last_login_at`` as an aware datetime; unparseable sorts oldest.

    Compared as instants, not strings: rows carry mixed precision
    (``…:00Z`` vs ``…:00.123456Z``) and ``"."`` sorts before ``"Z"``.
    """
    value = profile.last_login_at or ""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return _EPOCH
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def live_profile_rank(profile: UserProfile) -> Tuple[datetime, bool, str]:
    """Sort key (descending) that puts the live profile of an email first.

    One email can own several PROFILE rows: the pre-Cognito login keyed users
    by a numeric employee ID (``USER#<employee id>``), the current one by the
    Cognito ``sub`` uuid, and nothing retired the old rows. Most recent login
    wins; on a tie a non-numeric id beats a legacy numeric one; the id itself
    breaks any remaining tie so the choice never depends on GSI order.

    Public because ``scripts/audit_user_duplicates.py`` must pick the same
    live row the API does before it retires the others.
    """
    return (_login_instant(profile), not profile.user_id.isdigit(), profile.user_id)


def item_to_profile(item: dict) -> UserProfile:
    """Convert a users-table PROFILE item to a UserProfile."""
    created_at = _heal_iso(item.get("createdAt", ""))
    return UserProfile(
        user_id=item["userId"],
        email=item["email"],
        name=item.get("name", ""),
        roles=item.get("roles", []),
        picture=item.get("picture"),
        email_domain=item.get("emailDomain", ""),
        created_at=created_at,
        last_login_at=_heal_iso(item.get("lastLoginAt", "")) or created_at,
        status=item.get("status", "active")
    )


class UserRepository:
    """DynamoDB repository for user operations.

    Table Schema:
        PK: USER#<user_id>
        SK: PROFILE

    GSIs:
        UserIdIndex: userId (for admin deep links)
        EmailIndex: email (for exact email lookup)
        EmailDomainIndex: GSI2PK=DOMAIN#<domain>, GSI2SK=lastLoginAt
        StatusLoginIndex: GSI3PK=STATUS#<status>, GSI3SK=lastLoginAt

    Every table call in an ``async`` method runs on a worker thread
    (``asyncio.to_thread``): boto3 is synchronous, and app-api is one uvicorn
    process, so a call made directly from a coroutine held the event loop for
    the DynamoDB round trip — on the cookie-session path that is every
    request. ``query_users_by_status`` stays synchronous for its synchronous
    callers; ``list_users_by_status`` wraps it.
    """

    def __init__(self, table_name: str = None):
        """Initialize repository with table name from env or parameter."""
        if table_name is None:
            table_name = os.getenv("DYNAMODB_USERS_TABLE_NAME", "")

        self._table_name = table_name
        self._enabled = bool(table_name)

        if self._enabled:
            self.dynamodb = boto3.resource('dynamodb')
            self.table = self.dynamodb.Table(table_name)
            logger.info(f"UserRepository initialized with table: {table_name}")
        else:
            self.dynamodb = None
            self.table = None
            logger.info("UserRepository disabled - no table configured")

    @property
    def enabled(self) -> bool:
        """Check if user repository is enabled."""
        return self._enabled

    # ========== Single User Operations ==========

    async def get_user(self, user_id: str) -> Optional[UserProfile]:
        """
        Get user by ID using primary key.
        Use this for internal operations where you have the user_id.
        """
        if not self._enabled:
            return None

        try:
            response = await asyncio.to_thread(
                self.table.get_item,
                Key={
                    "PK": f"USER#{user_id}",
                    "SK": "PROFILE"
                }
            )

            if 'Item' not in response:
                return None

            return self._item_to_profile(response['Item'])
        except ClientError as e:
            logger.error(f"Error getting user {user_id}: {e}")
            return None

    async def get_user_by_user_id(self, user_id: str) -> Optional[UserProfile]:
        """
        Get user by userId attribute via UserIdIndex GSI.
        Use this for admin deep links where you only have the raw user ID.
        """
        if not self._enabled:
            return None

        try:
            response = await asyncio.to_thread(
                self.table.query,
                IndexName="UserIdIndex",
                KeyConditionExpression="userId = :userId",
                ExpressionAttributeValues={
                    ":userId": user_id
                },
                Limit=1
            )

            items = response.get("Items", [])
            if not items:
                return None

            return self._item_to_profile(items[0])
        except ClientError as e:
            logger.error(f"Error getting user by userId {user_id}: {e}")
            return None

    async def get_users_by_email(self, email: str) -> List[UserProfile]:
        """Every PROFILE row for an email (case-insensitive), live one first.

        ``EmailIndex`` has no sort key and email is not unique in this table
        (see ``live_profile_rank``), so this reads every page and orders the
        rows itself rather than trusting whichever one DynamoDB returns first.
        """
        if not self._enabled:
            return []

        try:
            kwargs: dict = {
                "IndexName": "EmailIndex",
                "KeyConditionExpression": "email = :email",
                "ExpressionAttributeValues": {":email": email.lower()},
            }
            items: List[dict] = []
            while True:
                response = await asyncio.to_thread(self.table.query, **kwargs)
                items.extend(response.get("Items", []))
                last_key = response.get("LastEvaluatedKey")
                if not last_key:
                    break
                kwargs["ExclusiveStartKey"] = last_key
        except ClientError as e:
            logger.error(f"Error getting users by email {email}: {e}")
            return []

        profiles = [self._item_to_profile(item) for item in items]
        return sorted(profiles, key=live_profile_rank, reverse=True)

    async def get_user_by_email(self, email: str) -> Optional[UserProfile]:
        """The live profile for an email (case-insensitive lookup).

        When several rows share the email, returns the one ``get_users_by_email``
        ranks first and logs the rest, so the duplicates stay visible until
        they are cleaned up.
        """
        profiles = await self.get_users_by_email(email)
        if not profiles:
            return None

        if len(profiles) > 1:
            logger.warning(
                "EmailIndex has %d profiles for one email; using %s, ignoring %s",
                len(profiles),
                profiles[0].user_id,
                [p.user_id for p in profiles[1:]],
            )
        return profiles[0]

    async def create_user(self, profile: UserProfile) -> UserProfile:
        """Create a new user record."""
        if not self._enabled:
            raise RuntimeError("UserRepository is not enabled - no table configured")

        item = self._profile_to_item(profile)

        try:
            await asyncio.to_thread(
                self.table.put_item,
                Item=item,
                ConditionExpression="attribute_not_exists(PK)"
            )
            logger.info(f"Created new user: {profile.user_id} ({profile.email})")
            return profile
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise ValueError(f"User {profile.user_id} already exists")
            logger.error(f"Error creating user: {e}")
            raise

    async def update_user(self, profile: UserProfile) -> UserProfile:
        """Update existing user record (full replace)."""
        if not self._enabled:
            raise RuntimeError("UserRepository is not enabled - no table configured")

        item = self._profile_to_item(profile)

        try:
            await asyncio.to_thread(self.table.put_item, Item=item)
            logger.debug(f"Updated user: {profile.user_id}")
            return profile
        except ClientError as e:
            logger.error(f"Error updating user {profile.user_id}: {e}")
            raise

    async def upsert_user(self, profile: UserProfile) -> Tuple[UserProfile, bool]:
        """
        Create or update user.

        Returns:
            Tuple of (profile, is_new_user)
        """
        if not self._enabled:
            # Return the profile as-is if disabled, treating as "existing"
            return profile, False

        existing = await self.get_user(profile.user_id)

        if existing:
            await self._update_keeping_status(profile, existing)
            return profile, False
        else:
            await self.create_user(profile)
            await self._warn_on_email_collision(profile)
            return profile, True

    async def _update_keeping_status(self, profile: UserProfile, existing: UserProfile) -> None:
        """Write a returning user's profile, keeping ``createdAt`` and ``status``.

        Sign-in builds the profile as ``ACTIVE``; status is the admin's to set,
        so the stored one wins. The write is conditioned on the status just read,
        so an admin suspending the user between that read and this write is not
        overwritten: on a mismatch the row is re-read once and the write retried.
        """
        for attempt in range(2):
            profile.created_at = existing.created_at
            profile.status = existing.status
            try:
                await self._put_if_status(profile, existing.status)
                return
            except ClientError as e:
                if e.response["Error"]["Code"] != "ConditionalCheckFailedException" or attempt:
                    raise
            fresh = await self.get_user(profile.user_id)
            if fresh is None:
                await self.create_user(profile)
                return
            existing = fresh

    async def _put_if_status(self, profile: UserProfile, expected: UserStatus) -> None:
        condition = "#status = :expected"
        if expected == UserStatus.ACTIVE:
            # A legacy row with no ``status`` attribute reads back as active.
            condition = f"attribute_not_exists(#status) OR {condition}"
        await asyncio.to_thread(
            self.table.put_item,
            Item=self._profile_to_item(profile),
            ConditionExpression=condition,
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={":expected": expected.value},
        )
        logger.debug(f"Updated user: {profile.user_id}")

    async def set_status(self, user_id: str, new_status: UserStatus) -> Optional[UserProfile]:
        """Set one user's status (and its ``StatusLoginIndex`` key). The admin write path.

        Returns the updated profile, or ``None`` when the user has no profile row.
        """
        if not self._enabled:
            raise RuntimeError("UserRepository is not enabled - no table configured")

        try:
            response = await asyncio.to_thread(
                self.table.update_item,
                Key={"PK": f"USER#{user_id}", "SK": "PROFILE"},
                UpdateExpression="SET #status = :status, GSI3PK = :gsi3pk",
                ConditionExpression="attribute_exists(PK)",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={
                    ":status": new_status.value,
                    ":gsi3pk": f"STATUS#{new_status.value}",
                },
                ReturnValues="ALL_NEW",
            )
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return None
            logger.error(f"Error setting status for user {user_id}: {e}")
            raise
        logger.info(f"Set user {user_id} status to {new_status.value}")
        return self._item_to_profile(response["Attributes"])

    async def _warn_on_email_collision(self, profile: UserProfile) -> None:
        """Log when a brand-new profile's email already belongs to another id.

        That is how the legacy duplicates were born: the login changed which
        claim becomes the user id, and the new id got a fresh row beside the
        old one. Runs only on creation, so returning users pay nothing.
        """
        others = [
            p.user_id
            for p in await self.get_users_by_email(profile.email)
            if p.user_id != profile.user_id
        ]
        if others:
            logger.warning(
                "New user %s shares its email with existing profile(s) %s",
                profile.user_id,
                others,
            )

    # ========== List Operations ==========

    async def list_users_by_domain(
        self,
        domain: str,
        limit: int = 25,
        last_evaluated_key: Optional[dict] = None
    ) -> Tuple[List[UserListItem], Optional[dict]]:
        """
        List users by email domain, sorted by last login (descending).
        Uses EmailDomainIndex GSI.
        """
        if not self._enabled:
            return [], None

        try:
            kwargs = {
                "IndexName": "EmailDomainIndex",
                "KeyConditionExpression": "GSI2PK = :pk",
                "ExpressionAttributeValues": {
                    ":pk": f"DOMAIN#{domain.lower()}"
                },
                "ScanIndexForward": False,  # Most recent first
                "Limit": limit
            }

            if last_evaluated_key:
                kwargs["ExclusiveStartKey"] = last_evaluated_key

            response = await asyncio.to_thread(self.table.query, **kwargs)
            items = [self._item_to_list_item(item) for item in response.get("Items", [])]
            next_key = response.get("LastEvaluatedKey")

            return items, next_key
        except ClientError as e:
            logger.error(f"Error listing users by domain {domain}: {e}")
            return [], None

    async def list_users_by_status(
        self,
        status: str = "active",
        limit: int = 25,
        last_evaluated_key: Optional[dict] = None
    ) -> Tuple[List[UserListItem], Optional[dict]]:
        """
        List users by status, sorted by last login (descending).
        Uses StatusLoginIndex GSI.
        """
        return await asyncio.to_thread(self.query_users_by_status, status, limit, last_evaluated_key)

    def query_users_by_status(
        self,
        status: str = "active",
        limit: int = 25,
        last_evaluated_key: Optional[dict] = None
    ) -> Tuple[List[UserListItem], Optional[dict]]:
        """:meth:`list_users_by_status` for synchronous callers (it blocks on DynamoDB either way)."""
        if not self._enabled:
            return [], None

        try:
            kwargs = {
                "IndexName": "StatusLoginIndex",
                "KeyConditionExpression": "GSI3PK = :pk",
                "ExpressionAttributeValues": {
                    ":pk": f"STATUS#{status}"
                },
                "ScanIndexForward": False,  # Most recent first
                "Limit": limit
            }

            if last_evaluated_key:
                kwargs["ExclusiveStartKey"] = last_evaluated_key

            response = self.table.query(**kwargs)
            items = [self._item_to_list_item(item) for item in response.get("Items", [])]
            next_key = response.get("LastEvaluatedKey")

            return items, next_key
        except ClientError as e:
            logger.error(f"Error listing users by status {status}: {e}")
            return [], None

    async def count_active_users(self) -> Optional[int]:
        """How many users are active, via a COUNT query on StatusLoginIndex.

        ``Select="COUNT"`` returns only a tally, so nothing is transferred per
        user — but DynamoDB still pages, hence the loop. Callers use this as a
        denominator for "roughly how many people is this aimed at"; it moves as
        people join and sign in, so treat it as an estimate.

        **Cannot be filtered by role.** That index is projected ``INCLUDE``
        with userId/email/name/emailDomain and not ``roles``, so a filter on
        roles has nothing to evaluate against. Returns None if the repository
        is disabled or the query fails, which means "unknown", never zero.
        """
        if not self._enabled:
            return None

        try:
            total = 0
            kwargs: dict = {
                "IndexName": "StatusLoginIndex",
                "KeyConditionExpression": "GSI3PK = :pk",
                "ExpressionAttributeValues": {":pk": "STATUS#active"},
                "Select": "COUNT",
            }
            while True:
                response = await asyncio.to_thread(self.table.query, **kwargs)
                total += int(response.get("Count", 0))
                last_key = response.get("LastEvaluatedKey")
                if not last_key:
                    return total
                kwargs["ExclusiveStartKey"] = last_key
        except ClientError as e:
            logger.error(f"Error counting active users: {e}")
            return None

    # ========== Helper Methods ==========

    def _profile_to_item(self, profile: UserProfile) -> dict:
        """Convert UserProfile to DynamoDB item with all keys."""
        status_value = profile.status.value if isinstance(profile.status, UserStatus) else profile.status

        item = {
            # Primary key
            "PK": f"USER#{profile.user_id}",
            "SK": "PROFILE",
            # Attributes
            "userId": profile.user_id,
            "email": profile.email.lower(),
            "name": profile.name,
            "roles": profile.roles,
            "emailDomain": profile.email_domain.lower(),
            "createdAt": profile.created_at,
            "lastLoginAt": profile.last_login_at,
            "status": status_value,
            # GSI keys for EmailDomainIndex
            "GSI2PK": f"DOMAIN#{profile.email_domain.lower()}",
            "GSI2SK": profile.last_login_at,
            # GSI keys for StatusLoginIndex
            "GSI3PK": f"STATUS#{status_value}",
            "GSI3SK": profile.last_login_at,
        }

        if profile.picture:
            item["picture"] = profile.picture

        return item

    def _item_to_profile(self, item: dict) -> UserProfile:
        """Convert DynamoDB item to UserProfile."""
        return item_to_profile(item)

    def _item_to_list_item(self, item: dict) -> UserListItem:
        """Convert DynamoDB item to UserListItem."""
        # GSI queries may not project lastLoginAt, but GSI2SK/GSI3SK contain the same value
        last_login = _heal_iso(
            item.get("lastLoginAt")
            or item.get("GSI3SK")  # StatusLoginIndex sort key
            or item.get("GSI2SK")  # EmailDomainIndex sort key
            or item.get("createdAt", "")
        )
        # StatusLoginIndex does not project ``status``, but its partition key is the
        # status, and keys are always projected. Without this every suspended or
        # inactive row listed from that index read as "active".
        status = item.get("status")
        if not status and str(item.get("GSI3PK", "")).startswith("STATUS#"):
            status = item["GSI3PK"].removeprefix("STATUS#")
        return UserListItem(
            user_id=item["userId"],
            email=item["email"],
            name=item.get("name", ""),
            status=status or "active",
            last_login_at=last_login,
            email_domain=item.get("emailDomain")
        )
