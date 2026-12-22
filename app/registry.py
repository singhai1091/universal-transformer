"""Loads integration configs (YAML or JSON) and saves approved changes. Every approved change is also versioned
in the DB (IntegrationVersion).

Where the files live depends on UT_CONFIG_STORE (see configstore.py): in database mode (default) the database is
the source of truth and this registry reads a private local copy that is refreshed when another instance changes
something; in files mode it reads and writes the integrations folder directly."""
from __future__ import annotations

import json
import threading
from pathlib import Path

import yaml
from pydantic import ValidationError

from . import configstore, settings, templates
from .schemas import Integration


class ConfigError(ValueError):
    pass


class Registry:
    def __init__(self, directory: Path, use_store: bool = False, cache: Path | None = None):
        """use_store: the app's own registry in database mode; a Registry built on a folder (tools, tests) reads
        that folder. cache: where the local copy goes (default: a private folder for this process)."""
        self.seed_dir = directory
        if use_store:
            self.store: configstore.Store | None = configstore.Store(cache or configstore.cache_dir())
            self.dir = self.store.dir
        else:
            self.store = None
            self.dir = directory
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[tuple, Integration, Path]] = {}
        self._raw_cache: dict[str, tuple[float, dict]] = {}

    def bootstrap(self) -> list[str]:
        """At start-up (database mode): import seed-folder files the database has never had, then load the copy."""
        if not self.store:
            return []
        added = self.store.import_folder(self.seed_dir)
        self.store.sync(force=True)
        self._cache.clear()
        self._raw_cache.clear()
        return added

    def refresh(self) -> None:
        """Check now whether another instance changed a configuration (normally at most every few seconds)."""
        if self.store:
            self.store.sync(force=True)

    def _files(self) -> list[Path]:
        if self.store:
            self.store.sync()
        return sorted(p for ext in ("*.yaml", "*.yml", "*.json") for p in self.dir.glob(ext))

    @staticmethod
    def parse_text(text: str) -> Integration:
        try:
            raw = yaml.safe_load(text)  # YAML is a superset of JSON
        except yaml.YAMLError as e:
            raise ConfigError(f"Invalid YAML/JSON: {e}") from e
        if not isinstance(raw, dict):
            raise ConfigError("Config must be a mapping/object")
        return Registry.parse_dict(raw)

    @staticmethod
    def parse_dict(raw: dict) -> Integration:
        if raw.get("extends"):
            raw = registry.resolve(raw)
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
        problems: list[str] = []
        if integ.large_file.enabled:
            from .large_files import check_config
            problems += [f"large_file: {p}" for p in check_config(integ)]
        if integ.merge.enabled:
            from .merge import check_config as check_merge
            problems += [f"merge: {p}" for p in check_merge(integ)]
        if integ.depends_on:
            from .flows import check_config as check_flows
            problems += check_flows(integ)
        from .transform.mapping import MappingError, tokenize
        for d in integ.depends_on:
            for label, path in (("key", d.key), ("matches", d.matches)):
                try:
                    tokenize(path)
                except MappingError as e:
                    problems.append(f"depends_on.{label}: {e}")
        for label, path in (("expect_reply.key", integ.expect_reply and integ.expect_reply.key),
                            ("reply_for.key", integ.reply_for and integ.reply_for.key),
                            ("reply_for.status", integ.reply_for and integ.reply_for.status)):
            if path:
                try:
                    if "*" in tokenize(path):
                        problems.append(f"{label}: one value is needed, not a list ({path})")
                except MappingError as e:
                    problems.append(f"{label}: {e}")
        if problems:
            raise ConfigError("; ".join(problems))
        return integ

    def _raw(self, path: Path) -> dict:
        """The file's own config (before templates are applied), cached by modification time."""
        mtime = path.stat().st_mtime
        hit = self._raw_cache.get(str(path))
        if hit and hit[0] == mtime:
            return hit[1]
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as e:
            raise ConfigError(f"Invalid YAML/JSON: {e}") from e
        if not isinstance(raw, dict):
            raise ConfigError("Config must be a mapping/object")
        self._raw_cache[str(path)] = (mtime, raw)
        return raw

    def _chain(self, raw: dict) -> list[Path]:
        paths, seen = [], set()
        while raw.get("extends"):
            base = str(raw["extends"])
            if base in seen or len(paths) >= templates.MAX_DEPTH:
                raise ConfigError(f"Template chain too deep or circular at '{base}'")
            seen.add(base)
            p = next((f for f in self._files() if self._safe_raw(f).get("id") == base), None)
            if p is None:
                raise ConfigError(f"Template '{base}' (extends) not found")
            paths.append(p)
            raw = self._raw(p)
        return paths

    def _safe_raw(self, path: Path) -> dict:
        try:
            return self._raw(path)
        except ConfigError:
            return {}

    def resolve(self, raw: dict) -> dict:
        """Apply `extends:` templates, base first."""
        chain = [self._raw(p) for p in self._chain(raw)]
        merged: dict = {}
        for base in reversed(chain):
            merged = templates.merge(merged, base) if merged else {k: v for k, v in base.items()}
        merged.pop("template", None)            # being a template is not inherited
        return templates.finish(templates.merge(merged, raw))

    def _load(self, path: Path) -> Integration:
        raw = self._raw(path)
        key = (path.stat().st_mtime,) + tuple(p.stat().st_mtime for p in self._chain(raw))
        cached = self._cache.get(str(path))
        if cached and cached[0] == key:
            return cached[1]
        integ = self.parse_dict(dict(raw))
        self._cache[str(path)] = (key, integ, path)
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
                if self._safe_raw(p).get("id") == integration_id or p.stem == integration_id:
                    return p
        return None

    def raw_text(self, integration_id: str) -> str | None:
        p = self.path_for(integration_id)
        return p.read_text(encoding="utf-8") if p else None

    def save(self, text: str, expected_id: str | None = None, *, user: str | None = None,
             source: str = "approval") -> Integration:
        integ = self.parse_text(text)
        if expected_id and integ.id != expected_id:
            raise ConfigError(f"id in body ('{integ.id}') does not match URL ('{expected_id}')")
        with self._lock:
            path = self.path_for(integ.id) or (self.dir / f"{integ.id}.yaml")
            if path.suffix == ".json":
                text = json.dumps(yaml.safe_load(text), indent=2)
            if self.store:
                self.store.put(path.relative_to(self.dir).as_posix(), text, integration_id=integ.id,
                               source=source, user=user)
            else:
                tmp = path.with_suffix(path.suffix + ".tmp")
                tmp.write_text(text, encoding="utf-8")
                tmp.replace(path)  # atomic
            self._cache.pop(str(path), None)
        return integ

    def delete(self, integration_id: str, *, user: str | None = None, source: str = "approval") -> bool:
        p = self.path_for(integration_id)
        if not p:
            return False
        if self.store:
            self.store.remove(p.relative_to(self.dir).as_posix(), source=source, user=user)
        else:
            p.unlink()
        self._cache.pop(str(p), None)
        return True

    def write_side_file(self, path: str, content: str, user: str | None = None) -> str:
        """Add or replace a side file (XSLT) that configurations name by path."""
        rel = configstore.check_path(path, side=True)
        if self.store:
            self.store.put(rel, content, kind="side", source="upload", user=user)
        else:
            target = self.dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        return rel

    def delete_side_file(self, path: str, user: str | None = None) -> bool:
        rel = configstore.check_path(path, side=True)
        if not (self.dir / rel).exists():
            return False
        if self.store:
            self.store.remove(rel, kind="side", source="upload", user=user)
        else:
            (self.dir / rel).unlink()
        return True

    def side_files(self) -> list[dict]:
        if self.store:
            return self.store.side_files()
        out = []
        for f in sorted(self.dir.rglob("*")):
            if f.is_file() and f.suffix in configstore.SIDE_SUFFIXES:
                out.append({"path": f.relative_to(self.dir).as_posix(), "size": f.stat().st_size,
                            "source": "folder", "updated_by": None, "updated_at": None, "sha": None})
        return out


registry = Registry(settings.INTEGRATIONS_DIR, use_store=configstore.mode() == "database")
