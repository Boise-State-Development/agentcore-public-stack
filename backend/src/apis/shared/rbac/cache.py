"""In-memory cache for AppRole data with TTL support."""

import os
import asyncio
import hashlib
import logging
from typing import Dict, Optional, List, Any, Sequence
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass

from .models import AppRole, UserEffectivePermissions

logger = logging.getLogger(__name__)


def roles_fingerprint(roles: Optional[Sequence[str]]) -> str:
    """Stable short digest of a caller's JWT roles.

    Part of the user-permissions cache key. ``resolve_user_permissions``
    derives its result *purely* from ``user.roles``, so the cache key has to
    cover the roles too — keying on ``user_id`` alone lets two requests that
    carry the same subject but different roles read each other's entries.

    That is not hypothetical: the API-key path and the cookie-session path
    build a ``User`` for the *same* ``user_id``, and an API-key request whose
    role hydration produced a different list would otherwise serve (and
    poison) the SPA session's permissions for the whole 5-minute TTL.

    Sorted before hashing because permission resolution unions across roles
    and is therefore order-independent — ``["Staff", "OFFICE365"]`` and
    ``["OFFICE365", "Staff"]`` must not occupy two entries.
    """
    normalized = "\x00".join(sorted(roles or []))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


@dataclass
class CacheEntry:
    """Cache entry with TTL tracking."""

    value: Any
    expires_at: datetime

    @property
    def is_expired(self) -> bool:
        return datetime.now(timezone.utc) >= self.expires_at


class AppRoleCache:
    """
    In-memory cache for AppRole data with TTL support.

    Cache invalidation occurs:
    - Automatically when TTL expires
    - Manually when admin updates roles (via invalidate methods), on the
      task that served the write
    - On every other app-api task within one poll, when
      ``role_changes.run_role_change_watcher`` sees the shared counter move
    - On application restart (cache is not persistent)

    Cache Layers:
    - Layer 1: User Permissions Cache (per-user, 5 min TTL)
    - Layer 2: Role Cache (per-role, 10 min TTL)
    - Layer 3: JWT Mapping Cache (per-JWT-role, 10 min TTL)
    """

    def __init__(self):
        """Initialize cache with configurable TTLs from environment."""
        # Get TTLs from environment (in minutes)
        user_ttl_minutes = int(
            os.environ.get("APP_ROLE_USER_CACHE_TTL_MINUTES", "5")
        )
        role_ttl_minutes = int(
            os.environ.get("APP_ROLE_ROLE_CACHE_TTL_MINUTES", "10")
        )
        mapping_ttl_minutes = int(
            os.environ.get("APP_ROLE_MAPPING_CACHE_TTL_MINUTES", "10")
        )

        self.DEFAULT_USER_TTL = timedelta(minutes=user_ttl_minutes)
        self.DEFAULT_ROLE_TTL = timedelta(minutes=role_ttl_minutes)
        self.DEFAULT_MAPPING_TTL = timedelta(minutes=mapping_ttl_minutes)

        self._user_cache: Dict[str, CacheEntry] = {}
        self._role_cache: Dict[str, CacheEntry] = {}
        self._jwt_mapping_cache: Dict[str, CacheEntry] = {}
        self._lock = asyncio.Lock()

        logger.info(
            f"AppRoleCache initialized with TTLs: "
            f"user={user_ttl_minutes}min, role={role_ttl_minutes}min, "
            f"mapping={mapping_ttl_minutes}min"
        )

    # =========================================================================
    # User Permissions Cache
    # =========================================================================

    @staticmethod
    def _user_key(user_id: str, fingerprint: str) -> str:
        return f"user:{user_id}:{fingerprint}"

    async def get_user_permissions(
        self, user_id: str, fingerprint: str
    ) -> Optional[UserEffectivePermissions]:
        """Get cached user permissions for this user *and* role set."""
        entry = self._user_cache.get(self._user_key(user_id, fingerprint))
        if entry and not entry.is_expired:
            return entry.value
        return None

    async def set_user_permissions(
        self,
        user_id: str,
        fingerprint: str,
        permissions: UserEffectivePermissions,
        ttl: Optional[timedelta] = None,
    ):
        """Cache user permissions under this user *and* role set."""
        ttl = ttl or self.DEFAULT_USER_TTL
        self._user_cache[self._user_key(user_id, fingerprint)] = CacheEntry(
            value=permissions, expires_at=datetime.now(timezone.utc) + ttl
        )

    # =========================================================================
    # Role Cache
    # =========================================================================

    async def get_role(self, role_id: str) -> Optional[AppRole]:
        """Get cached role."""
        entry = self._role_cache.get(f"role:{role_id}")
        if entry and not entry.is_expired:
            return entry.value
        return None

    async def set_role(self, role: AppRole, ttl: Optional[timedelta] = None):
        """Cache role."""
        ttl = ttl or self.DEFAULT_ROLE_TTL
        self._role_cache[f"role:{role.role_id}"] = CacheEntry(
            value=role, expires_at=datetime.now(timezone.utc) + ttl
        )

    # =========================================================================
    # JWT Mapping Cache
    # =========================================================================

    async def get_jwt_mapping(self, jwt_role: str) -> Optional[List[str]]:
        """Get cached JWT role -> AppRole IDs mapping."""
        entry = self._jwt_mapping_cache.get(f"jwt:{jwt_role}")
        if entry and not entry.is_expired:
            return entry.value
        return None

    async def set_jwt_mapping(
        self, jwt_role: str, role_ids: List[str], ttl: Optional[timedelta] = None
    ):
        """Cache JWT role mapping."""
        ttl = ttl or self.DEFAULT_MAPPING_TTL
        self._jwt_mapping_cache[f"jwt:{jwt_role}"] = CacheEntry(
            value=role_ids, expires_at=datetime.now(timezone.utc) + ttl
        )

    # =========================================================================
    # Invalidation
    # =========================================================================

    async def invalidate_user(self, user_id: str):
        """Invalidate every cached role-set entry for a specific user."""
        prefix = f"user:{user_id}:"
        stale = [k for k in self._user_cache if k.startswith(prefix)]
        for key in stale:
            del self._user_cache[key]
        if stale:
            logger.debug(
                f"Invalidated user cache: {user_id} ({len(stale)} role-set entries)"
            )

    async def invalidate_role(self, role_id: str):
        """Invalidate cache for a specific role and all affected users."""
        async with self._lock:
            # Remove role cache
            role_key = f"role:{role_id}"
            if role_key in self._role_cache:
                del self._role_cache[role_key]

            # Clear all user caches (they may be affected)
            # In production, could be more targeted based on JWT mappings
            self._user_cache.clear()

            logger.info(
                f"Invalidated role cache: {role_id}, cleared all user caches"
            )

    async def invalidate_jwt_mapping(self, jwt_role: str):
        """Invalidate JWT mapping cache and clear all user permission caches."""
        key = f"jwt:{jwt_role}"
        if key in self._jwt_mapping_cache:
            del self._jwt_mapping_cache[key]

        # Clear affected user caches
        self._user_cache.clear()
        logger.debug(f"Invalidated JWT mapping cache: {jwt_role}")

    async def invalidate_all(self):
        """Invalidate all caches (nuclear option)."""
        async with self._lock:
            self._user_cache.clear()
            self._role_cache.clear()
            self._jwt_mapping_cache.clear()
            logger.info("Invalidated all AppRole caches")
        # Bump the cross-cache watermark so any process holding cached
        # user profiles re-reads on the next request, not after the TTL.
        # Imported here to avoid a circular import at module load time.
        from .version import bump_roles_version
        bump_roles_version()

    # =========================================================================
    # Statistics
    # =========================================================================

    def get_stats(self) -> Dict:
        """Get cache statistics for monitoring."""
        return {
            "userCacheSize": len(self._user_cache),
            "userCacheExpired": sum(
                1 for e in self._user_cache.values() if e.is_expired
            ),
            "roleCacheSize": len(self._role_cache),
            "roleCacheExpired": sum(
                1 for e in self._role_cache.values() if e.is_expired
            ),
            "jwtMappingCacheSize": len(self._jwt_mapping_cache),
            "jwtMappingCacheExpired": sum(
                1 for e in self._jwt_mapping_cache.values() if e.is_expired
            ),
        }

    async def cleanup_expired(self):
        """Remove expired entries from all caches."""
        async with self._lock:
            # Clean user cache
            expired_users = [
                k for k, v in self._user_cache.items() if v.is_expired
            ]
            for k in expired_users:
                del self._user_cache[k]

            # Clean role cache
            expired_roles = [
                k for k, v in self._role_cache.items() if v.is_expired
            ]
            for k in expired_roles:
                del self._role_cache[k]

            # Clean JWT mapping cache
            expired_mappings = [
                k for k, v in self._jwt_mapping_cache.items() if v.is_expired
            ]
            for k in expired_mappings:
                del self._jwt_mapping_cache[k]

            if expired_users or expired_roles or expired_mappings:
                logger.debug(
                    f"Cleaned up expired cache entries: "
                    f"users={len(expired_users)}, "
                    f"roles={len(expired_roles)}, "
                    f"mappings={len(expired_mappings)}"
                )


# Global cache instance (singleton)
_cache_instance: Optional[AppRoleCache] = None


def get_app_role_cache() -> AppRoleCache:
    """Get or create the global AppRoleCache instance."""
    global _cache_instance
    if _cache_instance is None:
        _cache_instance = AppRoleCache()
    return _cache_instance
