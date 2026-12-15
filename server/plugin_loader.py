"""
server/plugin_loader.py
─────────────────────────────────────────────────────────────
Universal Plugin Discovery and Lifecycle Manager for NujinAI.

Discovers, inspects, and mounts modules from:
  1. Installed plugins or symlinks under `plugins/`
  2. External plugin roots listed in `NUJIN_PLUGIN_PATHS` (os.pathsep-delimited)
  3. The current working directory if it contains a `plugin.json` (and is not the core repo)

This allows users and AI agents to keep all strategies, broker adapters,
indicators, and custom engines in their own isolated repository while keeping
`nujinSkills` read-only and cleanly upgradable.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import logging
import os
import re
import sys
from typing import Any, Dict, List, Optional

logger = logging.getLogger("PluginManager")

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PLUGINS_DIR = os.path.join(_ROOT, "plugins")
_SUBMODULE_DIRS = ("indicators", "brokers", "engine")


def _safe_module_token(name: str) -> str:
    return re.sub(r"[^0-9a-zA-Z_]", "_", name)


def _import_plugin_file(plugin_path: str, plugin_id: str, subdir: str, fname: str) -> Optional[Any]:
    """Import a single Python module from a plugin's indicators/, brokers/, or engine/ dir."""
    stem = fname[:-3] if fname.endswith(".py") else fname
    real_plugin_path = os.path.realpath(plugin_path)
    plugin_pkg = os.path.basename(real_plugin_path)
    file_path = os.path.join(real_plugin_path, subdir, f"{stem}.py")
    if not os.path.isfile(file_path):
        return None

    # Prefer normal package import when the folder is a valid Python identifier so
    # relative imports inside the plugin package continue to work seamlessly.
    if plugin_pkg.isidentifier():
        mod_name = f"{plugin_pkg}.{subdir}.{stem}"
        return importlib.import_module(mod_name)

    # Fallback for external repos with non-identifier names (e.g., "my-trading-repo")
    mod_name = f"nujin_plugin_{_safe_module_token(plugin_id)}_{subdir}_{_safe_module_token(stem)}"
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    spec = importlib.util.spec_from_file_location(mod_name, file_path)
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


class PluginManager:
    """Discovers and resolves plugins, their metadata, and their strategy paths."""

    @staticmethod
    def get_plugins_dir() -> str:
        return PLUGINS_DIR

    @classmethod
    def _candidate_plugin_roots(cls) -> List[tuple[str, str]]:
        """
        Returns ordered (entry_name, plugin_path) candidates from:
          1. plugins/* inside nujinSkills
          2. NUJIN_PLUGIN_PATHS env var (os.pathsep-separated plugin root directories)
          3. Current working directory if it contains a plugin.json (and is not nujinSkills root)
        """
        candidates: List[tuple[str, str]] = []

        if os.path.exists(PLUGINS_DIR):
            for entry in sorted(os.listdir(PLUGINS_DIR)):
                plugin_path = os.path.join(PLUGINS_DIR, entry)
                if os.path.isdir(plugin_path):
                    candidates.append((entry, plugin_path))

        env_paths = os.environ.get("NUJIN_PLUGIN_PATHS", "").strip()
        if env_paths:
            for raw in env_paths.split(os.pathsep):
                p = os.path.abspath(os.path.expanduser(raw.strip()))
                if p and os.path.isdir(p):
                    candidates.append((os.path.basename(p), p))

        try:
            cwd = os.path.abspath(os.getcwd())
            if os.path.realpath(cwd) != os.path.realpath(_ROOT):
                if os.path.isfile(os.path.join(cwd, "plugin.json")):
                    candidates.append((os.path.basename(cwd), cwd))
        except OSError:
            pass

        return candidates

    @classmethod
    def get_all_plugins(cls) -> List[Dict[str, Any]]:
        """
        Discovers all valid plugins from plugins/, NUJIN_PLUGIN_PATHS, and CWD (if plugin.json exists).
        A valid plugin is any directory containing plugin.json or at least one of
        strategies/, brokers/, indicators/, or engine/.
        """
        plugins: List[Dict[str, Any]] = []
        try:
            seen_realpaths = set()
            for entry, plugin_path in cls._candidate_plugin_roots():
                real_plugin_path = os.path.realpath(plugin_path)
                if real_plugin_path in seen_realpaths:
                    continue
                seen_realpaths.add(real_plugin_path)

                manifest_file = os.path.join(plugin_path, "plugin.json")
                strat_dir = os.path.join(plugin_path, "strategies")
                brokers_dir = os.path.join(plugin_path, "brokers")
                indicators_dir = os.path.join(plugin_path, "indicators")
                engine_dir = os.path.join(plugin_path, "engine")

                has_any_surface = (
                    os.path.isfile(manifest_file)
                    or os.path.isdir(strat_dir)
                    or os.path.isdir(brokers_dir)
                    or os.path.isdir(indicators_dir)
                    or os.path.isdir(engine_dir)
                )
                if not has_any_surface:
                    continue

                manifest: Dict[str, Any] = {}
                if os.path.isfile(manifest_file):
                    try:
                        with open(manifest_file, "r", encoding="utf-8") as f:
                            manifest = json.load(f)
                    except Exception as e:
                        logger.warning(f"[PluginManager] Could not read manifest for {entry}: {e}")

                num_strategies = 0
                if os.path.isdir(strat_dir):
                    num_strategies = len([f for f in os.listdir(strat_dir) if f.endswith(".py") and not f.startswith("__")])

                broker_files: List[str] = []
                if os.path.isdir(brokers_dir):
                    broker_files = sorted(
                        f[:-3] for f in os.listdir(brokers_dir) if f.endswith(".py") and not f.startswith("__")
                    )

                indicator_files: List[str] = []
                if os.path.isdir(indicators_dir):
                    indicator_files = sorted(
                        f[:-3] for f in os.listdir(indicators_dir) if f.endswith(".py") and not f.startswith("__")
                    )

                skill_md_path = os.path.join(plugin_path, "SKILL.md")

                plugins.append({
                    "id": manifest.get("id", entry),
                    "name": manifest.get("name", entry.capitalize()),
                    "version": manifest.get("version", "1.0.0"),
                    "description": manifest.get("description", "Nujin Extension Plugin"),
                    "author": manifest.get("author", "Nujin User"),
                    "tier": manifest.get("tier", "CUSTOM"),
                    "is_pro": manifest.get("tier", "").upper() == "PRO" or bool(manifest.get("is_pro", False)),
                    "path": plugin_path,
                    "strategies_dir": strat_dir if os.path.isdir(strat_dir) else None,
                    "strategy_count": num_strategies,
                    "brokers_dir": brokers_dir if os.path.isdir(brokers_dir) else None,
                    "brokers": manifest.get("brokers", broker_files),
                    "indicators": indicator_files,
                    "skill_md": skill_md_path if os.path.isfile(skill_md_path) else None,
                    "features": manifest.get("features", []),
                })
        except Exception as e:
            logger.error(f"[PluginManager] Error scanning plugins: {e}")

        return plugins

    @classmethod
    def get_plugin_strategy_dirs(cls) -> List[str]:
        """Returns list of all existing strategy directories across all active plugins."""
        dirs = []
        for p in cls.get_all_plugins():
            sdir = p.get("strategies_dir")
            if sdir and os.path.exists(sdir):
                dirs.append(sdir)
        return dirs

    @classmethod
    def get_plugin_strategy_files(cls) -> List[Dict[str, Any]]:
        """
        Returns list of all strategy files found in all installed plugins.
        Each entry has: {filename, strategy_name, path, plugin_id, plugin_name, is_pro}
        """
        results = []
        for p in cls.get_all_plugins():
            sdir = p.get("strategies_dir")
            if not sdir or not os.path.exists(sdir):
                continue
            for fname in sorted(os.listdir(sdir)):
                if fname.endswith(".py") and not fname.startswith("__"):
                    results.append({
                        "filename": fname,
                        "strategy_name": fname[:-3],
                        "path": os.path.join(sdir, fname),
                        "plugin_id": p["id"],
                        "plugin_name": p["name"],
                        "is_pro": p.get("is_pro", False),
                    })
        return results

    @classmethod
    def resolve_strategy_path(cls, strategy_name: str) -> Optional[str]:
        """
        Resolves the full filesystem path for a strategy, checking:
        1. Direct file path (if strategy_name points to an existing .py file)
        2. Core strategies/<strategy_name>.py
        3. Any active plugin's strategies/<strategy_name>.py (plugins/, NUJIN_PLUGIN_PATHS, CWD)
        """
        if not strategy_name:
            return None

        if os.path.isfile(strategy_name):
            return os.path.abspath(strategy_name)

        clean_name = os.path.basename(strategy_name).replace(".py", "").strip()
        core_path = os.path.join(_ROOT, "strategies", f"{clean_name}.py")
        if os.path.isfile(core_path):
            return core_path

        for p in cls.get_all_plugins():
            sdir = p.get("strategies_dir")
            if sdir and os.path.isdir(sdir):
                candidate = os.path.join(sdir, f"{clean_name}.py")
                if os.path.isfile(candidate):
                    return candidate

        return None

    @classmethod
    def load_plugin_modules(cls) -> None:
        """
        Automatically discovers and imports all Python indicator, broker, and engine modules
        from all active plugins, ensuring custom indicators, broker adapters, data feeds, and
        engines register cleanly without modifying the open-source core codebase.
        """
        for p in cls.get_all_plugins():
            plugin_path = p.get("path")
            if not plugin_path or not os.path.exists(plugin_path):
                continue

            real_plugin_path = os.path.realpath(plugin_path)
            real_parent_dir = os.path.dirname(real_plugin_path)
            for p_dir in (real_parent_dir, real_plugin_path):
                if p_dir and p_dir not in sys.path:
                    sys.path.insert(0, p_dir)

            plugin_id = p.get("id", os.path.basename(real_plugin_path))

            for subdir in _SUBMODULE_DIRS:
                sub_path = os.path.join(real_plugin_path, subdir)
                if not os.path.isdir(sub_path):
                    continue
                for fname in sorted(os.listdir(sub_path)):
                    if fname.endswith(".py") and not fname.startswith("__"):
                        try:
                            _import_plugin_file(real_plugin_path, plugin_id, subdir, fname)
                            logger.info(f"[PluginManager] Auto-loaded {subdir} module: {plugin_id}/{subdir}/{fname}")
                        except Exception as e:
                            logger.warning(f"[PluginManager] Failed loading {subdir} {plugin_id}/{fname}: {e}")

    @classmethod
    async def start_plugin_services(cls) -> None:
        """
        Lifecycle Hook: Starts any registered background tasks or engines exposed by plugins
        (e.g. start() on singleton engines in plugin modules) dynamically with zero hardcoded references.
        """
        import asyncio

        for p in cls.get_all_plugins():
            plugin_path = p.get("path")
            if not plugin_path or not os.path.exists(plugin_path):
                continue

            real_plugin_path = os.path.realpath(plugin_path)
            plugin_pkg = os.path.basename(real_plugin_path)
            plugin_id = p.get("id", plugin_pkg)
            engine_dir = os.path.join(real_plugin_path, "engine")
            if not os.path.isdir(engine_dir):
                continue

            for fname in sorted(os.listdir(engine_dir)):
                if not (fname.endswith(".py") and not fname.startswith("__")):
                    continue
                stem = fname[:-3]
                mod_name = (
                    f"{plugin_pkg}.engine.{stem}"
                    if plugin_pkg.isidentifier()
                    else f"nujin_plugin_{_safe_module_token(plugin_id)}_engine_{_safe_module_token(stem)}"
                )
                mod = sys.modules.get(mod_name)
                if not mod:
                    continue
                for attr_name in dir(mod):
                    obj = getattr(mod, attr_name)
                    if hasattr(obj, "start") and callable(getattr(obj, "start")) and not isinstance(obj, type):
                        try:
                            res = obj.start()
                            if asyncio.iscoroutine(res):
                                asyncio.create_task(res)
                            logger.info(f"[PluginManager] Started plugin service: {mod_name}.{attr_name}")
                        except Exception as e_start:
                            logger.warning(f"[PluginManager] Error starting {mod_name}.{attr_name}: {e_start}")


plugin_manager = PluginManager()
plugin_manager.load_plugin_modules()
