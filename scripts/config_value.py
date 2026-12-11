"""Print a setting of config.yaml, for install.bat. Example:  config_value.py paths.geopackage llm.default_model"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from nablus_ev.config import CFG  # noqa: E402

for name in sys.argv[1:]:
    value = CFG
    for key in name.split("."):
        value = value[key]
    print(value)
