"""Object storage interfaces and the Amazon S3 implementation."""

from .object_store import ObjectStore, ObjectStoreError
from .s3 import S3ObjectStore

__all__ = ["ObjectStore", "ObjectStoreError", "S3ObjectStore"]
