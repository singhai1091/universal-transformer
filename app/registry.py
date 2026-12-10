"""Loads integration configs from the integrations directory (YAML or JSON)
and saves edits made from the UI. Every save is also versioned in the DB."""
from __future__ import annotations

import json
import threading
from pathlib import Path

import yaml
from pydantic import ValidationError

from . import settings
from .schemas import Integration


class ConfigError(ValueError):
    pass


class Registry:
    def __init__(self, directory: Path):
        self.dir = directory
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, Integration, Path]] = {}

    def _files(self) -> list[Path]:
        return sorted(p for ext in ("*.yaml", "*.yml", "*.json") for p in self.dir.glob(ext))

    @staticmethod
    def parse_text(text: str) -> Integration:
        try:
            raw = yaml.safe_load(text)  # YAML is a superset of JSON
        except yaml.YAMLError as e:
            raise ConfigError(f"Invalid YAML/JSON: {e}") from e
        if not isinstance(raw, dict):
            raise ConfigError("Config must be a mapping/object")
        try:
            integ = Integration.model_validate(raw)
        except ValidationError as e:
            raise ConfigError(str(e)) from e
        from .validation import check_schema_definition
        for side in ("input_schema", "output_schema"):
            ref = getattr(integ.validation, side)
            if ref is not None:
                try:
                    check_schema_definition(ref)
                except ValueError as e:
                    raise ConfigError(f"validation.{side}: {e}") from e
        return integ

    def _load(self, path: Path) -> Integration:
        mtime = path.stat().st_mtime
        cached = self._cache.get(str(path))
        if cached and cached[0] == mtime:
            return cached[1]
        integ = self.parse_text(path.read_text(encoding="utf-8"))
        self._cache[str(path)] = (mtime, integ, path)
        return integ

    def all(self) -> list[tuple[Integration | None, Path, str | None]]:
        out = []
        for p in self._files():
            try:
                out.append((self._load(p), p, None))
            except ConfigError as e:
                out.append((None, p, str(e)))
        return out

    def get(self, integration_id: str) -> Integration | None:
        path = self.path_for(integration_id)
        return self._load(path) if path else None

    def path_for(self, integration_id: str) -> Path | None:
        for p in self._files():
            try:
                if self._load(p).id == integration_id:
                    return p
            except ConfigError:
                if p.stem == integration_id:
                    return p
        return None

    def raw_text(self, integration_id: str) -> str | None:
        p = self.path_for(integration_id)
        return p.read_text(encoding="utf-8") if p else None

    def save(self, text: str, expected_id: str | None = None) -> Integration:
        integ = self.parse_text(text)
        if expected_id and integ.id != expected_id:
            raise ConfigError(f"id in body ('{integ.id}') does not match URL ('{expected_id}')")
        with self._lock:
            path = self.path_for(integ.id) or (self.dir / f"{integ.id}.yaml")
            if path.suffix == ".json":
                text = json.dumps(yaml.safe_load(text), indent=2)
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(path)  # atomic
            self._cache.pop(str(path), None)
        return integ

    def delete(self, integration_id: str) -> bool:
        p = self.path_for(integration_id)
        if not p:
            return False
        p.unlink()
        self._cache.pop(str(p), None)
        return True


registry = Registry(settings.INTEGRATIONS_DIR)
