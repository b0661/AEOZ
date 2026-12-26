"""Admin UI components for AEOZdash.

This module provides functions to generate administrative UI components
for AEOZdash.
"""

import json
import re
from typing import Any, Optional, Union

from loguru import logger
from starlette.requests import Request

from aeoz.applications.aeozdash.aeozclient import AeozClient, AeozClientError
from aeoz.applications.aeozdash.components.action import (
    action_attrs,
    client_error,
    dispatch,
    status_of,
    unknown_status,
)
from aeoz.applications.aeozdash.components.configcard.details import get_nested_value
from aeoz.applications.aeozdash.components.html import (
    FT,
    H3,
    Card,
    Details,
    Div,
    DivHStacked,
    DividerLine,
    FastHTML,
    Grid,
    Input,
    Options,
    P,
    Select,
    Summary,
    UkIcon,
)
from aeoz.applications.aeozdash.components.widgets import ConfigButton, Error, Success
from aeoz.applications.aeozdash.context import export_import_directory
from aeoz.applications.aeozdash.pages.adminaeozdashconfig import AdminAEOZdashConfig
from aeoz.applications.aeozdash.pages.adminrunlogs import AdminRunLogs
from aeoz.applications.aeozdash.pages.admintranslations import AdminTranslations
from aeoz.applications.aeozdash.pageservices import PageServices
from aeoz.applications.aeozdash.translation import N_, tr
from aeoz.utils.datetimeutil import to_datetime

# Tag in the name of an exported configuration file, it must not lead to another directory
EXPORT_FILE_TAG = re.compile(r"[\w .-]+")

# Headings of the categories of the Admin page, by category
CATEGORY_TITLES = {
    "aeozdash_configuration": N_("AEOZdash configuration"),
    "cache": N_("Cache"),
    "configuration": N_("Configuration"),
    "database": N_("Database"),
    "run_logs": N_("Run logs"),
}


# Route of the Admin page
PAGE_PATH = "/aeozdash/admin"


def _input_value_js(name: str) -> str:
    """Return the JavaScript expression of the value of the input ``name``."""
    return f"document.querySelector(\"[name='{name}']\").value"


def _clear_cache(aeoz: AeozClient) -> FT:
    """Clear all cache files on the AEOZ application; return the status."""
    try:
        aeoz.clear_cache()
    except AeozClientError as e:
        return client_error(tr("Can not clear all cache files on the AEOZ application"), e)
    return Success(tr("Cleared all cache files on the AEOZ application"))


def _clear_expired_cache(aeoz: AeozClient) -> FT:
    """Clear the expired cache files on the AEOZ application; return the status."""
    try:
        aeoz.clear_expired_cache()
    except AeozClientError as e:
        return client_error(tr("Can not clear expired cache files on the AEOZ application"), e)
    return Success(tr("Cleared expired cache files on the AEOZ application"))


def _save_to_file(aeoz: AeozClient) -> FT:
    """Save the configuration of the AEOZ application to its file; return the status."""
    try:
        config_file_path = aeoz.save_config_file()
    except AeozClientError as e:
        return client_error(tr("Can not save actual config to file on the AEOZ application"), e)
    return Success(
        tr("Saved configuration to '{path}' on the AEOZ application", path=config_file_path)
    )


def _revert_to_backup(
    aeoz: AeozClient, data: dict, config_backup: Optional[dict[str, dict[str, Any]]]
) -> FT:
    """Revert the configuration to the selected backup (``backup_metadata``); return the status."""
    metadata = data.get("backup_metadata", None)
    if not (metadata and config_backup):
        return Error(
            tr("Can not revert to backup configuration on the AEOZ application: No backup selected")
        )
    date_time = metadata.split(" ")[0]
    backup_id = next(
        (
            bkup_id
            for bkup_id, bkup_meta in config_backup.items()
            if bkup_meta.get("date_time") == date_time
        ),
        None,
    )
    if not backup_id:
        return Error(
            tr(
                "Can not revert to backup on the AEOZ application: Invalid backup "
                "datetime {date_time}",
                date_time=date_time,
            )
        )
    try:
        aeoz.revert_config(backup_id)
    except AeozClientError as e:
        return client_error(
            tr(
                "Can not revert to backup `{backup_id}` on the AEOZ application",
                backup_id=backup_id,
            ),
            e,
        )
    return Success(
        tr(
            "Reverted configuration to backup `{backup_id}` on the AEOZ application",
            backup_id=backup_id,
        )
    )


def _export_to_file(data: dict, config: Optional[dict[str, Any]], next_tag: str) -> FT:
    """Export the configuration to a file of AEOZdash (``export_to_file_tag``); return the status."""
    aeozdash_hostname = tr("AEOZdash server")
    export_to_file_tag = data.get("export_to_file_tag") or next_tag
    export_to_file_path = export_import_directory.joinpath(f"eos_config_{export_to_file_tag}.json")
    try:
        if not config:
            raise ValueError(tr("No config from the AEOZ application"))
        if not EXPORT_FILE_TAG.fullmatch(export_to_file_tag):
            raise ValueError(
                tr(
                    "Only letters, digits, spaces and the characters _ . - are allowed "
                    "in the file name"
                )
            )
        if export_to_file_path.is_symlink():
            raise ValueError(tr("The file is a symbolic link"))
        export_to_file_path.parent.mkdir(parents=True, exist_ok=True)
        with export_to_file_path.open("w", encoding="utf-8", newline="\n") as fd:
            json.dump(config, fd, indent=4, sort_keys=True)
    except Exception as e:
        return Error(
            tr(
                "Can not export actual config to '{path}' on '{host}': {error}",
                path=export_to_file_path,
                host=aeozdash_hostname,
                error=e,
            )
        )
    return Success(
        tr(
            "Exported to '{path}' on '{host}'",
            path=export_to_file_path,
            host=aeozdash_hostname,
        )
    )


def _import_from_file(aeoz: AeozClient, data: dict) -> FT:
    """Import the configuration from a file of AEOZdash (``import_file_name``); return the status."""
    aeozdash_hostname = tr("AEOZdash server")
    import_file_name = data.get("import_file_name", None)
    import_file_path = next(
        (f for f in export_import_directory.glob("*.json") if f.name == import_file_name), None
    )
    if not import_file_path:
        return Error(
            tr(
                "Can not import config from '{name}', not found in '{directory}' on '{host}'",
                name=import_file_name,
                directory=export_import_directory,
                host=aeozdash_hostname,
            )
        )
    try:
        with import_file_path.open("r", encoding="utf-8", newline=None) as fd:
            import_config = json.load(fd)
        aeoz.replace_config(import_config)
    except Exception as e:
        return Error(
            tr(
                "Can not import config from '{name}' on '{host}': {error}",
                name=import_file_name,
                host=aeozdash_hostname,
                error=e,
            )
        )
    return Success(
        tr(
            "Config imported from '{path}' on '{host}'",
            path=import_file_path,
            host=aeozdash_hostname,
        )
        + " "
        + tr(
            "Settings that are not in the file stay as they are, e.g. devices "
            "added since the export. Passwords and tokens are not part of an "
            "export, enter them again on a new system."
        )
    )


def _vacuum_database(aeoz: AeozClient) -> FT:
    """Remove old data records from the database of the AEOZ application; return the status."""
    try:
        aeoz.vacuum_database()
    except AeozClientError as e:
        return client_error(
            tr("Can not remove old data records from database on the AEOZ application"), e
        )
    return Success(tr("Removed old data records from database on the AEOZ application"))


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
    category = "cache"
    table = {
        "clear": lambda data: _clear_cache(aeoz),
        "clear-expired": lambda data: _clear_expired_cache(aeoz),
    }
    status = dispatch(data, table, category)

    return (
        category,
        [
            unknown_status(data, status, table),
            Card(
                Details(
                    Summary(
                        Grid(
                            DivHStacked(
                                UkIcon(icon="play"),
                                ConfigButton(
                                    tr("Clear all"),
                                    hx_swap="innerHTML",
                                    **action_attrs(PAGE_PATH, "clear", category=category),
                                ),
                                P(tr("cache files on the AEOZ application")),
                            ),
                            status_of(data, status, "clear"),
                        ),
                        cls="list-none",
                    ),
                    P(tr("Clear all cache files on the AEOZ application.")),
                ),
            ),
            Card(
                Details(
                    Summary(
                        Grid(
                            DivHStacked(
                                UkIcon(icon="play"),
                                ConfigButton(
                                    tr("Clear expired"),
                                    hx_swap="innerHTML",
                                    **action_attrs(PAGE_PATH, "clear-expired", category=category),
                                ),
                                P(tr("cache files on the AEOZ application")),
                            ),
                            status_of(data, status, "clear-expired"),
                        ),
                        cls="list-none",
                    ),
                    P(tr("Clear expired cache files on the AEOZ application.")),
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
    aeozdash_hostname = tr("AEOZdash server")

    category = "configuration"
    config_file_path = "<unknown>"
    try:
        if config:
            config_file_path = get_nested_value(config, ["general", "config_file_path"])
    except Exception as e:
        logger.debug(f"general.config_file_path: {e}")
    export_to_file_next_tag = to_datetime(as_string="YYYYMMDDHHmmss")
    table = {
        "save_to_file": lambda data: _save_to_file(aeoz),
        "revert_to_backup": lambda data: _revert_to_backup(aeoz, data, config_backup),
        "export_to_file": lambda data: _export_to_file(data, config, export_to_file_next_tag),
        "import_from_file": lambda data: _import_from_file(aeoz, data),
    }
    status = dispatch(data, table, category)

    # Update for display, in case we added a new file before
    import_from_file_names = sorted([f.name for f in list(export_import_directory.glob("*.json"))])
    if config_backup is None:
        revert_to_backup_metadata_list = [tr("Backup list not available")]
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
            unknown_status(data, status, table),
            Card(
                Details(
                    Summary(
                        Grid(
                            DivHStacked(
                                UkIcon(icon="play"),
                                ConfigButton(
                                    tr("Save to file"),
                                    hx_swap="innerHTML",
                                    **action_attrs(PAGE_PATH, "save_to_file", category=category),
                                ),
                                P(tr("'{path}' on the AEOZ application", path=config_file_path)),
                            ),
                            status_of(data, status, "save_to_file"),
                        ),
                        cls="list-none",
                    ),
                    P(
                        tr(
                            "Save actual configuration to '{path}' on the AEOZ application.",
                            path=config_file_path,
                        )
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
                                    tr("Revert to backup"),
                                    hx_swap="innerHTML",
                                    **action_attrs(
                                        PAGE_PATH,
                                        "revert_to_backup",
                                        category=category,
                                        js={
                                            "backup_metadata": _input_value_js(
                                                "selected_backup_metadata"
                                            )
                                        },
                                    ),
                                ),
                                Select(
                                    *Options(*revert_to_backup_metadata_list),
                                    id="backup_metadata",
                                    name="selected_backup_metadata",  # Name of hidden input field with selected value
                                    cls="w-auto mr-2",
                                    placeholder=tr("Select backup"),
                                ),
                            ),
                            status_of(data, status, "revert_to_backup"),
                        ),
                        cls="list-none",
                    ),
                    P(tr("Revert configuration to a backup on the AEOZ application.")),
                ),
            ),
            Card(
                Details(
                    Summary(
                        Grid(
                            DivHStacked(
                                UkIcon(icon="play"),
                                ConfigButton(
                                    tr("Export to file"),
                                    hx_swap="innerHTML",
                                    **action_attrs(
                                        PAGE_PATH,
                                        "export_to_file",
                                        category=category,
                                        js={
                                            "export_to_file_tag": _input_value_js(
                                                "chosen_export_file_tag"
                                            )
                                        },
                                    ),
                                ),
                                P("'eos_config_"),
                                Input(
                                    id="export_file_tag",
                                    name="chosen_export_file_tag",
                                    value=export_to_file_next_tag,
                                ),
                                P(".json'"),
                            ),
                            status_of(data, status, "export_to_file"),
                        ),
                        cls="list-none",
                    ),
                    P(
                        tr(
                            "Export actual configuration to '{name}' on '{host}'.",
                            name="eos_config_" + export_to_file_next_tag + ".json",
                            host=aeozdash_hostname,
                        )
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
                                    tr("Import from file"),
                                    hx_swap="innerHTML",
                                    **action_attrs(
                                        PAGE_PATH,
                                        "import_from_file",
                                        category=category,
                                        js={
                                            "import_file_name": _input_value_js(
                                                "selected_import_file_name"
                                            )
                                        },
                                    ),
                                ),
                                Select(
                                    *Options(*import_from_file_names),
                                    id="import_file_name",
                                    name="selected_import_file_name",  # Name of hidden input field with selected value
                                    cls="w-auto mr-2",
                                    placeholder=tr("Select file"),
                                ),
                            ),
                            status_of(data, status, "import_from_file"),
                        ),
                        cls="list-none",
                    ),
                    P(
                        tr(
                            "Import configuration from config file on '{host}'.",
                            host=aeozdash_hostname,
                        )
                    ),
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
    category = "database"

    table = {"vacuum": lambda data: _vacuum_database(aeoz)}
    status = dispatch(data, table, category)

    return (
        category,
        [
            unknown_status(data, status, table),
            Card(
                Details(
                    Summary(
                        Grid(
                            DivHStacked(
                                UkIcon(icon="play"),
                                ConfigButton(
                                    tr("Vacuum"),
                                    hx_swap="innerHTML",
                                    **action_attrs(PAGE_PATH, "vacuum", category=category),
                                ),
                                P(
                                    tr(
                                        "Remove old data records from database on the AEOZ application"
                                    )
                                ),
                            ),
                            status_of(data, status, "vacuum"),
                        ),
                        cls="list-none",
                    ),
                    P(tr("Remove old data records from database on the AEOZ application.")),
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
        logger.warning(f"Can not retrieve configuration from {aeoz.base_url}: {e}")
        return client_error(tr("Can not retrieve configuration from {url}", url=aeoz.base_url), e)

    rows = []
    last_category = ""
    for category, admin in [
        AdminCache(aeoz, data, config),
        AdminConfig(aeoz, data, config, config_backup),
        AdminDatabase(aeoz, data, config),
        AdminRunLogs(aeoz),
        AdminAEOZdashConfig(),
        AdminTranslations(),
    ]:
        if category != last_category:
            rows.append(H3(tr(CATEGORY_TITLES[category])))
            rows.append(DividerLine())
            last_category = category
        if isinstance(admin, list):
            for card in admin:
                rows.append(card)
        else:
            rows.append(admin)

    return Div(*rows, cls="space-y-4")


def register_routes(app: FastHTML, services: PageServices) -> None:
    """Add the routes of the Admin page to the AEOZdash application.

    Args:
        app: The AEOZdash application.
        services: What the routes of all pages share.
    """

    @app.get("/aeozdash/admin")
    def get_aeozdash_admin(request: Request) -> Div:
        """Serve the AEOZdash Admin page.

        Args:
            request (Request): The incoming FastHTML request.

        Returns:
            Div: The Admin page component.
        """
        return Admin(services.aeoz)

    @app.post("/aeozdash/admin")
    def post_aeozdash_admin(request: Request, data: dict) -> Div:
        """Provide control data to the Admin page.

        Args:
            request (Request): The incoming FastHTML request.
            data (dict): User-submitted data from the Admin page.

        Returns:
            Div: The Admin page component.
        """
        return Admin(services.aeoz, data)
