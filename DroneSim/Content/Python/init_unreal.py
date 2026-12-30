from pathlib import Path
from runpy import run_path

import unreal


repo_root = Path(__file__).resolve().parents[3]
scanner = repo_root / "_orca_workspace" / "01_inventory" / "scan_ue_assets.py"
if scanner.is_file():
    run_path(str(scanner), run_name="__main__")
else:
    unreal.log_warning(f"AeroSELD asset index script was not found: {scanner}")
