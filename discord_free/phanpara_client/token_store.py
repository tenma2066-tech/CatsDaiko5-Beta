"""Token store: AccessToken / RefreshToken / playerId, mode 0600.

Refresh tokens ROTATE on every refresh (REPORT3 §4.1): the response always
carries a new RefreshToken and the old one must be considered dead. Rules
enforced here:

- Single writer: this file is the only place tokens are persisted; callers
  must overwrite with the newest pair immediately after each refresh.
- Atomic writes: write to a temp file in the same directory, chmod 0600,
  then os.replace(). A crash mid-write never leaves a truncated store.
- The file is created 0600 from the start (os.open with mode), never
  world-readable even briefly.
"""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path


@dataclass
class TokenState:
    player_id: str | None = None
    access_token: str | None = None
    refresh_token: str | None = None
    # Client-side identifiers sent in transfer/login DTOs. Generated once
    # and kept stable so the server sees a consistent "device".
    # DeviceId: the real client persists a UUID on-device (REPORT4 §2),
    # so a UUID string matches the real format. SequenceId is supplied by
    # the platform basis layer; its exact format and how strictly the
    # server validates it remain open (REPORT4 §7-3) —
    # TODO(verify-20261213).
    # Last Master-Version seen in a response header. The server
    # answers 426 when this is stale/zero on /master-groups
    # (live-confirmed 2026-12-13), so it must persist across runs.
    master_version: str | None = None
    device_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    sequence_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    updated_at: str | None = None

    def to_dict(self) -> dict:
        return {
            "player_id": self.player_id,
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "master_version": self.master_version,
            "device_id": self.device_id,
            "sequence_id": self.sequence_id,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "TokenState":
        return cls(
            player_id=data.get("player_id"),
            access_token=data.get("access_token"),
            refresh_token=data.get("refresh_token"),
            master_version=data.get("master_version"),
            device_id=data.get("device_id") or str(uuid.uuid4()),
            sequence_id=data.get("sequence_id") or str(uuid.uuid4()),
            updated_at=data.get("updated_at"),
        )


class TokenStore:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def load(self) -> TokenState:
        if not self.path.exists():
            # Materialise the store on first use so the generated
            # device_id / sequence_id are FIXED before any request is
            # built from them. Returning an ephemeral TokenState here
            # would hand each caller a different random DeviceId (the
            # Execute request and the stored identity would diverge).
            state = TokenState()
            self.save(state)
            return state
        with open(self.path, encoding="utf-8") as fh:
            return TokenState.from_dict(json.load(fh))

    def save(self, state: TokenState) -> None:
        state.updated_at = datetime.now(timezone.utc).isoformat()
        payload = json.dumps(state.to_dict(), ensure_ascii=False, indent=2)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(
            dir=str(self.path.parent), prefix=".tokens-", suffix=".tmp"
        )
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp, self.path)
            os.chmod(self.path, 0o600)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def update_tokens(
        self,
        *,
        player_id: str | None = None,
        access_token: str | None = None,
        refresh_token: str | None = None,
    ) -> TokenState:
        """Overwrite the token pair (rotation-safe: newest wins, saved at once)."""
        state = self.load()
        if player_id is not None:
            state.player_id = player_id
        if access_token is not None:
            state.access_token = access_token
        if refresh_token is not None:
            # Rotation: the new RefreshToken replaces the old one atomically
            # together with the new AccessToken. Never keep the old RT.
            state.refresh_token = refresh_token
        self.save(state)
        return state
