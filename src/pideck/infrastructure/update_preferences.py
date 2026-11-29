"""Per-user PiDeck update-rail preference.

Stored in its own ``updates.yaml`` so ``pideck.yaml`` stays readable by older
releases after a rollback.
"""

import logging
import os
from pathlib import Path
import tempfile

import yaml


_LOGGER = logging.getLogger(__name__)


class UpdatePreferences:
    """Load and atomically save whether GitHub prereleases are included."""

    def __init__(self, path: Path) -> None:
        """Create a repository for one user's update-rail preference."""
        self.path = path

    def load(self) -> bool:
        """Return whether beta updates are enabled; default off when missing or invalid."""
        try:
            data = yaml.safe_load(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return False
        except (OSError, UnicodeError, yaml.YAMLError) as error:
            _LOGGER.warning("Unable to read update settings path=%s error=%s", self.path, error)
            return False
        if isinstance(data, dict) and data.get("version") == 1:
            return data.get("beta") is True
        _LOGGER.warning("Invalid update settings path=%s", self.path)
        return False

    def save(self, beta: bool) -> None:
        """Atomically persist ``beta``; raises ``OSError`` when the file cannot be written."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.path.parent,
                prefix=f".{self.path.name}.", suffix=".tmp", delete=False,
            ) as file:
                temporary = Path(file.name)
                yaml.safe_dump({"version": 1, "beta": bool(beta)}, file, sort_keys=False)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
