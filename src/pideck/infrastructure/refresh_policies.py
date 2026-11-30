"""Persist Settings → Display refresh overrides next to display.yaml."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import yaml

from pideck.domain.configuration import RefreshRatePolicy
from pideck.domain.errors import ConfigurationError, ConfigurationValidationError


class RefreshPolicyStore:
    """Load and save the shared browser refresh override."""

    def __init__(self, path: Path) -> None:
        """Create a store at ``refresh-policies.yaml`` beside other user prefs."""
        self.path = path

    def load_browsers(self) -> RefreshRatePolicy | None:
        """Return the browsers override, or ``None`` to keep the catalog default."""
        try:
            document = yaml.safe_load(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, UnicodeError, yaml.YAMLError) as error:
            raise ConfigurationError(f"Unable to read refresh policies: {error}") from error
        if document is None:
            return None
        if not isinstance(document, dict):
            raise ConfigurationError("Invalid saved refresh policies")
        version = document.get("version")
        if version != 1:
            raise ConfigurationError("Invalid saved refresh policies")
        raw = document.get("browsers")
        if raw is None:
            return None
        if not isinstance(raw, str) or not raw.strip():
            raise ConfigurationError("Invalid saved refresh policies")
        try:
            return RefreshRatePolicy.from_storage(raw)
        except ConfigurationValidationError as error:
            raise ConfigurationError("Invalid saved refresh policies") from error

    def save_browsers(self, policy: RefreshRatePolicy | None) -> None:
        """Replace or clear the browsers override."""
        document: dict[str, object] = {"version": 1}
        if policy is not None:
            document["browsers"] = policy.to_storage()
        temporary: Path | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.path.parent,
                delete=False,
                prefix=".refresh-policies-",
                suffix=".tmp",
            ) as handle:
                temporary = Path(handle.name)
                yaml.safe_dump(document, handle, default_flow_style=False, allow_unicode=True)
            os.replace(temporary, self.path)
            temporary = None
        except OSError as error:
            raise ConfigurationError(f"Unable to save refresh policies: {error}") from error
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
