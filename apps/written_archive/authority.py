"""Archive store permissions are separate from ephemeral preview and source rights."""
from abc import ABC, abstractmethod


class ArchiveStoreAuthority(ABC):
    @abstractmethod
    def projection_epoch(self):
        """Pure atomic revision of complete current grants and their deadlines."""
        raise NotImplementedError

    @abstractmethod
    def authorize(self, *, provider_id, subject_id, role, auth_epoch, action, resource):
        """Return aware UTC deadline or None. Resources include exact namespace and pins."""
        raise NotImplementedError


class ArchiveReviewAuthority(ABC):
    """Explicit independent current technical/editorial review grants."""

    @abstractmethod
    def projection_epoch(self):
        """Pure atomic revision of complete current review grants."""
        raise NotImplementedError

    @abstractmethod
    def authorize(self, *, provider_id, subject_id, role, auth_epoch, action, resource):
        """Return aware UTC deadline or None; no scholarly or publication grant."""
        raise NotImplementedError
