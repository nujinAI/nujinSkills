"""
server/services/strategy_loader.py - Dynamic Strategy Discovery & Reflection.
Single Source of Truth for resolving strategy metadata and instantiating strategy classes
from core strategies/ directory or installed plugins with Freqtrade interface shimming.
"""
import os
import sys
import threading
import types
import importlib.util
import logging
from typing import Optional, Any, Dict, Tuple

from server.state_manager import state_manager, strategy_registry

try:
    from server.plugin_loader import plugin_manager
except ImportError:
    plugin_manager = None

logger = logging.getLogger("StrategyLoader")
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_PARENT = os.path.abspath(os.path.join(_ROOT, ".."))
if _PARENT not in sys.path:
    sys.path.insert(0, _PARENT)

_CLASS_CACHE_LOCK = threading.RLock()
_CLASS_CACHE: Dict[str, Tuple[int, int, int, type]] = {}


def _ensure_freqtrade_shim():
    """Ensures freqtrade.strategy mocks are available in sys.modules so strategy files can be imported cleanly."""
    if "freqtrade" not in sys.modules:
        ft_mod = types.ModuleType("freqtrade")
        ft_strat_mod = types.ModuleType("freqtrade.strategy")

        class _IStrategy:
            INTERFACE_VERSION = 3
            timeframe = '15m'
            can_short = True
            stoploss = -0.02
            minimal_roi = {}

            def populate_indicators(self, df, metadata):
                return df

            def populate_entry_trend(self, df, metadata):
                return df

            def populate_exit_trend(self, df, metadata):
                return df

        class _Parameter:
            def __init__(self, *args, **kwargs):
                self.value = kwargs.get('default', args[0] if len(args) > 0 else 0)

            def __int__(self):
                return int(self.value)

            def __float__(self):
                return float(self.value)

            def __repr__(self):
                return str(self.value)

        ft_strat_mod.DecimalParameter = _Parameter
        ft_strat_mod.IntParameter = _Parameter
        ft_strat_mod.CategoricalParameter = lambda choices, default=None: default or choices[0]
        ft_strat_mod.BooleanParameter = bool
        sys.modules["freqtrade"] = ft_mod
        sys.modules["freqtrade.strategy"] = ft_strat_mod


def load_strategy_instance(strategy_name: str) -> Optional[Any]:
    """
    Dynamically loads and instantiates a strategy class from a direct path,
    core strategies/, or any active plugin (plugins/, NUJIN_PLUGIN_PATHS, CWD).
    Single Source of Truth: Executes the actual Python class implementing the strategy.
    """
    _ensure_freqtrade_shim()
    strat_path = None
    if os.path.isfile(strategy_name):
        strat_path = os.path.abspath(strategy_name)
        clean_name = os.path.splitext(os.path.basename(strat_path))[0]
    else:
        clean_name = os.path.basename(strategy_name).replace(".py", "")
        candidate = os.path.join(_ROOT, "strategies", f"{clean_name}.py")
        if os.path.isfile(candidate):
            strat_path = candidate
        elif plugin_manager:
            resolved = plugin_manager.resolve_strategy_path(strategy_name)
            if resolved and os.path.isfile(resolved):
                strat_path = resolved

    if not strat_path or not os.path.isfile(strat_path):
        logger.warning(f"[StrategyLoader] Strategy file not found for '{strategy_name}'")
        return None

    abs_path = os.path.abspath(strat_path)
    try:
        st = os.stat(abs_path)
        sig = (st.st_ino, st.st_mtime_ns, st.st_size)
    except OSError:
        sig = None

    if sig is not None:
        with _CLASS_CACHE_LOCK:
            cached = _CLASS_CACHE.get(abs_path)
            if cached is not None and cached[:3] == sig:
                return cached[3]()

    try:
        mod_name = f"edge_strategy_{clean_name}"
        if mod_name in sys.modules:
            del sys.modules[mod_name]
        spec = importlib.util.spec_from_file_location(mod_name, abs_path)
        if not spec or not spec.loader:
            return None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = mod
        spec.loader.exec_module(mod)

        # Locate strategy class in module
        for attr_name in dir(mod):
            if attr_name in ("IStrategy", "type"):
                continue
            obj = getattr(mod, attr_name)
            if isinstance(obj, type) and ((hasattr(obj, "populate_indicators") and hasattr(obj, "populate_entry_trend")) or hasattr(obj, "generate_signals")):
                if sig is not None:
                    with _CLASS_CACHE_LOCK:
                        _CLASS_CACHE[abs_path] = (sig[0], sig[1], sig[2], obj)
                logger.info(f"[StrategyLoader] Successfully loaded strategy class: {attr_name} from {abs_path}")
                return obj()
    except Exception as e:
        logger.error(f"[StrategyLoader] Failed to load strategy instance for '{clean_name}': {e}")
    return None


def resolve_strategy_metadata(strategy_name: str, timeframe_override: Optional[str] = None) -> dict:
    """
    Resolves strategy metadata dynamically using data/strategies.json and data/state.json
    as the Single Source of Truth.
    """
    clean_name = os.path.splitext(os.path.basename(strategy_name))[0]

    # 1. Query data/strategies.json via strategy_registry
    strat_record = strategy_registry.get(clean_name)
    if not strat_record:
        # Sync with filesystem and retry
        strategy_registry.sync_with_filesystem()
        strat_record = strategy_registry.get(clean_name)

    # 2. Query data/state.json via state_manager
    curr_state = state_manager.get()

    symbol = None
    timeframe = timeframe_override
    thesis_props = {}

    if strat_record:
        cron_cfg = strat_record.get("cron_config", {})
        symbol = cron_cfg.get("symbol") or strat_record.get("symbol")
        if not timeframe:
            timeframe = cron_cfg.get("timeframe") or strat_record.get("timeframe")
        thesis_props = strat_record.get("thesis_props", {})

    # Fallback to state.json if still unpopulated
    if not symbol:
        symbol = curr_state.get("symbol", "OANDA:XAUUSD")
    if not timeframe:
        timeframe = curr_state.get("timeframe", "15m")
    if not thesis_props:
        thesis_props = curr_state.get("thesis_props", {})

    # Ensure required thesis properties
    if not thesis_props.get("title"):
        thesis_props["title"] = strat_record.get("name", clean_name) if strat_record else clean_name
    if not thesis_props.get("hypothesis"):
        thesis_props["hypothesis"] = strat_record.get("description", "Systematic Alpha Model") if strat_record else "Systematic Alpha Model"
    if not thesis_props.get("market"):
        thesis_props["market"] = symbol
    if not thesis_props.get("target_profile"):
        thesis_props["target_profile"] = curr_state.get("target_profile", "conservative")

    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "thesis_props": thesis_props,
        "strat_record": strat_record
    }
