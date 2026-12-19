"""Private R2 CV storage compatibility layer over the generic object store."""

from __future__ import annotations

from collections.abc import Mapping

from .object_storage import (
    CVStorageError,
    DisabledObjectStorage,
    MemoryObjectStorage,
    ObjectStorage,
    PresignedRequest,
    R2Config,
    R2ObjectStorage,
    StorageAccessError,
    StorageNotFoundError,
    StorageUnavailableError,
    StorageValidationError,
    StoredObject,
    build_object_key,
    load_backup_r2_config,
    load_r2_config,
    normalize_storage_mode,
    open_object_storage,
    presign_url,
    sigv4_headers,
    signed_url_ttl_seconds,
    validate_owned_key,
    validate_upload,
)

__all__ = [
    "CVStorageError",
    "DisabledObjectStorage",
    "MemoryObjectStorage",
    "ObjectStorage",
    "PresignedRequest",
    "R2Config",
    "R2CvStore",
    "R2ObjectStorage",
    "StorageAccessError",
    "StorageNotFoundError",
    "StorageUnavailableError",
    "StorageValidationError",
    "StoredObject",
    "build_object_key",
    "load_backup_r2_config",
    "load_r2_config",
    "normalize_storage_mode",
    "open_object_storage",
    "presign_url",
    "sigv4_headers",
    "signed_url_ttl_seconds",
    "validate_owned_key",
    "validate_upload",
]


class R2CvStore(R2ObjectStorage):
    """CV-bucket store; ``from_env`` respects R2_STORAGE_MODE (safe test default)."""

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        **kwargs: object,
    ) -> ObjectStorage:
        config = load_r2_config(env)
        if normalize_storage_mode(config.mode) == "disabled":
            return DisabledObjectStorage(config)
        if normalize_storage_mode(config.mode) == "test":
            return MemoryObjectStorage(config)
        return cls(config, **kwargs)
