"""Local Data Analytics Platform (MVP v0.1).

Typical use in a notebook::

    from analytics_platform import AnalyticsPlatform
    ap = AnalyticsPlatform.from_config()
    ap.scan()
"""

from .config import ConfigError, Settings, load_settings
from .core import AnalyticsPlatform, explore_file, filter_records, load_for_exploration

__all__ = ["AnalyticsPlatform", "ConfigError", "Settings", "explore_file", "filter_records", "load_settings",
           "load_for_exploration"]
__version__ = "0.1.0"
