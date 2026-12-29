#!.venv/bin/python
"""This module generates the OpenAPI specification of the AEOZ application `aeoz.applications.aeoz.main`.

The script can be executed directly to generate the OpenAPI specification
either to the standard output or to a specified file.

Usage:
    scripts/generate_openapi.py [--output-file OUTPUT_FILE]

Arguments:
    --output-file : Optional. The file path to write the OpenAPI specification to.

Example:
    scripts/generate_openapi.py --output-file openapi.json
"""

import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path

# Add the src directory to sys.path so import aeoz works in all cases
PROJECT_ROOT = Path(__file__).parent.parent
SRC_DIR = PROJECT_ROOT / "src"
sys.path.insert(0, str(SRC_DIR))

from aeoz.applications.aeoz.main import app
from aeoz.config.config import ConfigEOS
from aeoz.core.coreabc import get_config


def generate_openapi() -> dict:
    # Documentation mode: leave runtime state (e.g. optimization solution keys,
    # Home Assistant entity IDs) out of the specification.
    force_documentation_mode = ConfigEOS._force_documentation_mode
    ConfigEOS._force_documentation_mode = True
    try:
        # Make minimal config to make the generation reproducable
        config_eos = get_config(
            init={
                "with_init_settings": True,
                "with_env_settings": False,
                "with_dotenv_settings": False,
                "with_file_settings": False,
                "with_file_secret_settings": False,
            }
        )

        openapi_spec = app.openapi()
    finally:
        ConfigEOS._force_documentation_mode = force_documentation_mode

    config_schema = (
        openapi_spec.get("components", {})
        .get("schemas", {})
        .get("ConfigEOS", {})
        .get("properties", {})
    )

    # ---- General settings ----
    general = config_schema.get("general", {}).get("default")
    if general:
        general.update(
            {
                "config_file_path": "/home/user/.config/AEOZ/EOS.config.json",
                "config_folder_path": "/home/user/.config/AEOZ",
                "data_folder_path": "/home/user/.local/share/AEOZ",
                "data_output_path": "/home/user/.local/share/AEOZ/output",
            }
        )

    # ---- Logging settings ----
    logging_cfg = config_schema.get("logging", {}).get("default")
    if logging_cfg:
        logging_cfg["file_path"] = "/home/user/.local/share/AEOZ/output/eos.log"

    return openapi_spec


#: A development version stamp, e.g. ``v0.4.1.dev2612280930242081``; group 1 is the release.
DEVELOPMENT_STAMP = re.compile(r"\b(v?\d+\.\d+\.\d+)\.dev\d+\b")


def keep_development_stamp(text: str, output_file: str) -> str:
    """Keep the version stamp of the existing output file when only its dev suffix differs.

    The suffix changes with every commit; rewriting it would add a change to every generated
    file that ``tests/test_doc.py`` ignores anyway.

    Args:
        text: The newly generated document.
        output_file: The file it will be written to.

    Returns:
        The document, with the existing stamp if the release part is the same.
    """
    try:
        existing = Path(output_file).read_text(encoding="utf-8")
    except OSError:
        return text
    old = DEVELOPMENT_STAMP.search(existing)
    new = DEVELOPMENT_STAMP.search(text)
    if old is None or new is None or old.group(1) != new.group(1):
        return text
    return text.replace(new.group(0), old.group(0))


def main():
    """Main function to run the generation of the OpenAPI specification."""
    parser = argparse.ArgumentParser(description="Generate OpenAPI Specification")
    parser.add_argument(
        "--output-file", type=str, default=None, help="File to write the OpenAPI Specification to"
    )

    args = parser.parse_args()

    try:
        openapi_spec = generate_openapi()
        openapi_spec_str = json.dumps(openapi_spec, indent=2)
        if args.output_file:
            # Write to file
            openapi_spec_str = keep_development_stamp(openapi_spec_str, args.output_file)
            with open(args.output_file, "w", encoding="utf-8", newline="\n") as f:
                f.write(openapi_spec_str)
        else:
            # Write to std output
            print(openapi_spec_str)

    except Exception as e:
        print(f"Error during OpenAPI specification generation: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    # The EOS creates a config file if it finds none. Let it do so in a temporary
    # directory, not in the working directory (e.g. the repository root).
    with tempfile.TemporaryDirectory(prefix="eos-docs-") as app_dir:
        os.environ["AEOZ_DIR"] = app_dir
        os.environ["AEOZ_CONFIG_DIR"] = app_dir
        main()
