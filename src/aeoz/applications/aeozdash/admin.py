"""Admin UI components for AEOZdash.

This module provides functions to generate administrative UI components
for AEOZdash.
"""

import json
import re
from typing import Any, Optional, Union

from fasthtml.common import Select
from loguru import logger
from monsterui.franken import (  # Select, TODO: Select from FrankenUI does not work - using Select from FastHTML instead
    H3,
    Card,
    Details,
    Div,
    DivHStacked,
    DividerLine,
    Grid,
    Input,
    Options,
    P,
    Summary,
    UkIcon,
)

from aeoz.applications.aeozdash.aeozclient import AeozClient, AeozClientError
from aeoz.applications.aeozdash.components import ConfigButton, Error, Success
from aeoz.applications.aeozdash.configuration import get_nested_value
from aeoz.applications.aeozdash.context import export_import_directory, request_url_for
from aeoz.utils.datetimeutil import to_datetime

# Tag in the name of an exported configuration file, it must not lead to another directory
EXPORT_FILE_TAG = re.compile(r"[\w .-]+")


def AdminCache(
    aeoz: AeozClient, data: Optional[dict], config: Optional[dict[str, Any]]
) -> tuple[str, Union[Card, list[Card]]]:
    """Creates a cache management card.

    Args:
        aeoz (AeozClient): Client of the AEOZ application.
        data (Optional[dict]): Incoming data containing action and category for processing.

    Returns:
        tuple[str, Union[Card, list[Card]]]: A tuple containing the cache category label and the `Card` UI component.
    """
    aeozdash_hostname = "AEOZdash server"

    category = "cache"

    status_clear = (None,)
    status_clear_expired = (None,)
    if data and data.get("category", None) == category:
        # This data is for us
        if data["action"] == "clear":
            # Clear all cache files
            try:
                aeoz.clear_cache()
                status_clear = Success("Cleared all cache files on the AEOZ application")
            except AeozClientError as e:
                status_clear = Error(f"Can not clear all cache files on the AEOZ application: {e}")
        elif data["action"] == "clear-expired":
            # Clear expired cache files
            try:
                aeoz.clear_expired_cache()
                status_clear_expired = Success(
                    "Cleared expired cache files on the AEOZ application"
                )
            except AeozClientError as e:
                status_clear_expired = Error(
                    f"Can not clear expired cache files on the AEOZ application: {e}"
                )

    return (
        category,
        [
            Card(
                Details(
                    Summary(
                        Grid(
                            DivHStacked(
                                UkIcon(icon="play"),
                                ConfigButton(
                                    "Clear all",
                                    hx_post=request_url_for("/aeozdash/admin"),
                                    hx_target="#page-content",
                                    hx_swap="innerHTML",
                                    hx_vals='{"category": "cache", "action": "clear"}',
                                ),
                                P("cache files on the AEOZ application"),
                            ),
                            status_clear,
                        ),
                        cls="list-none",
                    ),
                    P("Clear all cache files on the AEOZ application."),
                ),
            ),
            Card(
                Details(
                    Summary(
                        Grid(
                            DivHStacked(
                                UkIcon(icon="play"),
                                ConfigButton(
                                    "Clear expired",
                                    hx_post=request_url_for("/aeozdash/admin"),
                                    hx_target="#page-content",
                                    hx_swap="innerHTML",
                                    hx_vals='{"category": "cache", "action": "clear-expired"}',
                                ),
                                P("cache files on the AEOZ application"),
                            ),
                            status_clear_expired,
                        ),
                        cls="list-none",
                    ),
                    P("Clear expired cache files on the AEOZ application."),
                ),
            ),
        ],
    )


def AdminConfig(
    aeoz: AeozClient,
    data: Optional[dict],
    config: Optional[dict[str, Any]],
    config_backup: Optional[dict[str, dict[str, Any]]],
) -> tuple[str, Union[Card, list[Card]]]:
    """Creates a configuration management card with save-to-file functionality.

    Args:
        aeoz (AeozClient): Client of the AEOZ application.
        data (Optional[dict]): Incoming data containing action and category for processing.

    Returns:
        tuple[str, Union[Card, list[Card]]]: A tuple containing the configuration category label and the `Card` UI component.
    """
    aeozdash_hostname = "AEOZdash server"

    category = "configuration"
    # save config file
    status = (None,)
    config_file_path = "<unknown>"
    try:
        if config:
            config_file_path = get_nested_value(config, ["general", "config_file_path"])
    except Exception as e:
        logger.debug(f"general.config_file_path: {e}")
    # revert to backup
    revert_to_backup_status = (None,)
    # export config file
    export_to_file_next_tag = to_datetime(as_string="YYYYMMDDHHmmss")
    export_to_file_status = (None,)
    # import config file
    import_from_file_status = (None,)

    if data and data.get("category", None) == category:
        # This data is for us
        if data["action"] == "save_to_file":
            # Safe current configuration to file
            try:
                config_file_path = aeoz.save_config_file()
                status = Success(
                    f"Saved configuration to '{config_file_path}' on the AEOZ application"
                )
            except AeozClientError as e:
                status = Error(f"Can not save actual config to file on the AEOZ application: {e}")
        elif data["action"] == "revert_to_backup":
            # Revert configuration to backup file
            metadata = data.get("backup_metadata", None)
            if metadata and config_backup:
                date_time = metadata.split(" ")[0]
                backup_id = None
                for bkup_id, bkup_meta in config_backup.items():
                    if bkup_meta.get("date_time") == date_time:
                        backup_id = bkup_id
                        break
                if backup_id:
                    try:
                        aeoz.revert_config(backup_id)
                        revert_to_backup_status = Success(
                            f"Reverted configuration to backup `{backup_id}` on the AEOZ application"
                        )
                    except AeozClientError as e:
                        revert_to_backup_status = Error(
                            f"Can not revert to backup `{backup_id}` on the AEOZ application: {e}"
                        )
                else:
                    revert_to_backup_status = Error(
                        f"Can not revert to backup `{backup_id}` on the AEOZ application: Invalid backup datetime {date_time}"
                    )
            else:
                revert_to_backup_status = Error(
                    "Can not revert to backup configuration on the AEOZ application: No backup selected"
                )
        elif data["action"] == "export_to_file":
            # Export current configuration to file
            export_to_file_tag = data.get("export_to_file_tag") or export_to_file_next_tag
            export_to_file_path = export_import_directory.joinpath(
                f"eos_config_{export_to_file_tag}.json"
            )
            try:
                if not config:
                    raise ValueError("No config from the AEOZ application")
                if not EXPORT_FILE_TAG.fullmatch(export_to_file_tag):
                    raise ValueError(
                        "Only letters, digits, spaces and the characters _ . - are allowed "
                        "in the file name"
                    )
                if export_to_file_path.is_symlink():
                    raise ValueError("The file is a symbolic link")
                export_to_file_path.parent.mkdir(parents=True, exist_ok=True)
                with export_to_file_path.open("w", encoding="utf-8", newline="\n") as fd:
                    json.dump(config, fd, indent=4, sort_keys=True)
                export_to_file_status = Success(
                    f"Exported to '{export_to_file_path}' on '{aeozdash_hostname}'"
                )
            except Exception as e:
                export_to_file_status = Error(
                    f"Can not export actual config to '{export_to_file_path}' on '{aeozdash_hostname}': {e}"
                )
        elif data["action"] == "import_from_file":
            import_file_name = data.get("import_file_name", None)
            import_from_file_pathes = list(
                export_import_directory.glob("*.json")
            )  # expand generator object
            import_file_path = None
            for f in import_from_file_pathes:
                if f.name == import_file_name:
                    import_file_path = f
            if import_file_path:
                try:
                    with import_file_path.open("r", encoding="utf-8", newline=None) as fd:
                        import_config = json.load(fd)
                    aeoz.replace_config(import_config)
                    import_from_file_status = Success(
                        f"Config imported from '{import_file_path}' on '{aeozdash_hostname}'"
                    )
                except Exception as e:
                    import_from_file_status = Error(
                        f"Can not import config from '{import_file_name}' on '{aeozdash_hostname}' {e}"
                    )
            else:
                import_from_file_status = Error(
                    f"Can not import config from '{import_file_name}', not found in '{export_import_directory}' on '{aeozdash_hostname}'"
                )

    # Update for display, in case we added a new file before
    import_from_file_names = sorted([f.name for f in list(export_import_directory.glob("*.json"))])
    if config_backup is None:
        revert_to_backup_metadata_list = ["Backup list not available"]
    else:
        revert_to_backup_metadata_list = sorted(
            [
                f"{backup_meta['date_time']} {backup_meta['version']}"
                for backup_id, backup_meta in config_backup.items()
            ]
        )

    return (
        category,
        [
            Card(
                Details(
                    Summary(
                        Grid(
                            DivHStacked(
                                UkIcon(icon="play"),
                                ConfigButton(
                                    "Save to file",
                                    hx_post=request_url_for("/aeozdash/admin"),
                                    hx_target="#page-content",
                                    hx_swap="innerHTML",
                                    hx_vals='{"category": "configuration", "action": "save_to_file"}',
                                ),
                                P(f"'{config_file_path}' on the AEOZ application"),
                            ),
                            status,
                        ),
                        cls="list-none",
                    ),
                    P(
                        f"Safe actual configuration to '{config_file_path}' on the AEOZ application."
                    ),
                ),
            ),
            Card(
                Details(
                    Summary(
                        Grid(
                            DivHStacked(
                                UkIcon(icon="play"),
                                ConfigButton(
                                    "Revert to backup",
                                    hx_post=request_url_for("/aeozdash/admin"),
                                    hx_target="#page-content",
                                    hx_swap="innerHTML",
                                    hx_vals='js:{ "category": "configuration", "action": "revert_to_backup", "backup_metadata": document.querySelector("[name=\'selected_backup_metadata\']").value }',
                                ),
                                Select(
                                    *Options(*revert_to_backup_metadata_list),
                                    id="backup_metadata",
                                    name="selected_backup_metadata",  # Name of hidden input field with selected value
                                    cls="border rounded px-3 py-2 mr-2",
                                    placeholder="Select backup",
                                ),
                            ),
                            revert_to_backup_status,
                        ),
                        cls="list-none",
                    ),
                    P(f"Revert configuration to backup on '{aeozdash_hostname}'."),
                ),
            ),
            Card(
                Details(
                    Summary(
                        Grid(
                            DivHStacked(
                                UkIcon(icon="play"),
                                ConfigButton(
                                    "Export to file",
                                    hx_post=request_url_for("/aeozdash/admin"),
                                    hx_target="#page-content",
                                    hx_swap="innerHTML",
                                    hx_vals='js:{"category": "configuration", "action": "export_to_file", "export_to_file_tag": document.querySelector("[name=\'chosen_export_file_tag\']").value }',
                                ),
                                P("'eos_config_"),
                                Input(
                                    id="export_file_tag",
                                    name="chosen_export_file_tag",
                                    value=export_to_file_next_tag,
                                ),
                                P(".json'"),
                            ),
                            export_to_file_status,
                        ),
                        cls="list-none",
                    ),
                    P(
                        f"Export actual configuration to 'eos_config_{export_to_file_next_tag}.json' on '{aeozdash_hostname}'."
                    ),
                ),
            ),
            Card(
                Details(
                    Summary(
                        Grid(
                            DivHStacked(
                                UkIcon(icon="play"),
                                ConfigButton(
                                    "Import from file",
                                    hx_post=request_url_for("/aeozdash/admin"),
                                    hx_target="#page-content",
                                    hx_swap="innerHTML",
                                    hx_vals='js:{ "category": "configuration", "action": "import_from_file", "import_file_name": document.querySelector("[name=\'selected_import_file_name\']").value }',
                                ),
                                Select(
                                    *Options(*import_from_file_names),
                                    id="import_file_name",
                                    name="selected_import_file_name",  # Name of hidden input field with selected value
                                    cls="border rounded px-3 py-2 mr-2",
                                    placeholder="Select file",
                                ),
                            ),
                            import_from_file_status,
                        ),
                        cls="list-none",
                    ),
                    P(f"Import configuration from config file on '{aeozdash_hostname}'."),
                ),
            ),
        ],
    )


def AdminDatabase(
    aeoz: AeozClient, data: Optional[dict], config: Optional[dict[str, Any]]
) -> tuple[str, Union[Card, list[Card]]]:
    """Creates a cache management card.

    Args:
        aeoz (AeozClient): Client of the AEOZ application.
        data (Optional[dict]): Incoming data containing action and category for processing.

    Returns:
        tuple[str, Union[Card, list[Card]]]: A tuple containing the cache category label and the `Card` UI component.
    """
    aeozdash_hostname = "AEOZdash server"

    category = "database"

    status_vacuum = (None,)
    if data and data.get("category", None) == category:
        # This data is for us
        if data["action"] == "vacuum":
            # Remove old records from database
            try:
                aeoz.vacuum_database()
                status_vacuum = Success(
                    "Removed old data records from database on the AEOZ application"
                )
            except AeozClientError as e:
                status_vacuum = Error(
                    f"Can not remove old data records from database on the AEOZ application: {e}"
                )

    return (
        category,
        [
            Card(
                Details(
                    Summary(
                        Grid(
                            DivHStacked(
                                UkIcon(icon="play"),
                                ConfigButton(
                                    "Vacuum",
                                    hx_post=request_url_for("/aeozdash/admin"),
                                    hx_target="#page-content",
                                    hx_swap="innerHTML",
                                    hx_vals='{"category": "database", "action": "vacuum"}',
                                ),
                                P("Remove old data records from database on the AEOZ application"),
                            ),
                            status_vacuum,
                        ),
                        cls="list-none",
                    ),
                    P("Remove old data records from database on the AEOZ application."),
                ),
            ),
        ],
    )


def Admin(aeoz: AeozClient, data: Optional[dict] = None) -> Div:
    """Generates the administrative dashboard layout.

    This includes configuration management and other administrative tools.

    Args:
        aeoz (AeozClient): Client of the AEOZ application.
        data (Optional[dict], optional): Incoming data to trigger admin actions. Defaults to None.

    Returns:
        Div: A `Div` component containing the assembled admin interface.
    """
    # Get current configuration and its backups from server
    try:
        config = aeoz.config()
        config_backup = aeoz.config_backups()
    except AeozClientError as e:
        warning_msg = f"Can not retrieve configuration from {aeoz.base_url}: {e}"
        logger.warning(warning_msg)
        return Error(warning_msg)

    rows = []
    last_category = ""
    for category, admin in [
        AdminCache(aeoz, data, config),
        AdminConfig(aeoz, data, config, config_backup),
        AdminDatabase(aeoz, data, config),
    ]:
        if category != last_category:
            rows.append(H3(category))
            rows.append(DividerLine())
            last_category = category
        if isinstance(admin, list):
            for card in admin:
                rows.append(card)
        else:
            rows.append(admin)

    return Div(*rows, cls="space-y-4")
