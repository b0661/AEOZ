"""Admin UI components for AEOZdash.

This module provides functions to generate administrative UI components
for AEOZdash.
"""

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Optional, Union

from loguru import logger
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import HTMLResponse, Response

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
    Button,
    ButtonLink,
    ButtonT,
    Card,
    Details,
    Div,
    DivHStacked,
    DividerLine,
    FastHTML,
    Form,
    HiddenInput,
    Input,
    Options,
    P,
    Select,
    Summary,
    TextArea,
    UkIcon,
    to_xml,
)
from aeoz.applications.aeozdash.components.pvmodule import PVModuleDataForm
from aeoz.applications.aeozdash.components.widgets import ConfigButton, Error, Success
from aeoz.applications.aeozdash.context import export_import_directory
from aeoz.applications.aeozdash.pages.adminaeozdashconfig import AdminAEOZdashConfig
from aeoz.applications.aeozdash.pages.adminrunlogs import AdminRunLogs
from aeoz.applications.aeozdash.pages.admintranslations import AdminTranslations
from aeoz.applications.aeozdash.pageservices import PageServices
from aeoz.applications.aeozdash.translation import N_, tr
from aeoz.config.configencrypt import PASSWORD_MIN_LENGTH
from aeoz.core.coreabc import get_config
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
MEASUREMENT_FILE_NAME = "measurement.json"


def config_files() -> list[Path]:
    """List JSON files available for merging, excluding the measurement export."""
    return sorted(
        (
            file
            for file in export_import_directory.glob("*.json")
            if file.name != MEASUREMENT_FILE_NAME
        ),
        key=lambda file: file.name,
    )


def _input_value_js(name: str) -> str:
    """Return the JavaScript expression of the value of the input ``name``."""
    return f"document.querySelector(\"[name='{name}']\").value"


def _set_restart_option(arguments: list[str], option: str, value: str) -> None:
    """Set or append one AEOZdash command-line option for the next process."""
    for index, argument in enumerate(arguments):
        if argument == option and index + 1 < len(arguments):
            arguments[index + 1] = value
            return
        if argument.startswith(f"{option}="):
            arguments[index] = f"{option}={value}"
            return
    arguments.extend((option, value))


def _restart_aeozdash_process() -> None:
    """Replace this AEOZdash process with one using the saved local listener settings."""
    config = get_config()
    arguments = list(sys.argv)
    _set_restart_option(arguments, "--host", str(config.server.aeozdash.host))
    _set_restart_option(arguments, "--port", str(config.server.aeozdash.port))
    logger.info("Restarting AEOZdash in place.")
    os.execve(sys.executable, [sys.executable, *arguments], os.environ.copy())  # noqa: S606


def _admin_action_card(
    button: FT, details: str, status: Optional[FT], *controls: FT, icon: str = "play"
) -> Card:
    """Render an Admin action with aligned controls and status.

    Args:
        button: The action button.
        details: The full explanation shown when the action disclosure opens.
        status: The result of the action, when one was submitted.
        *controls: Optional inputs used by the action.
        icon: The icon shown beside the action controls.

    Returns:
        Card: A compact Admin action card.
    """
    return Card(
        Details(
            Summary(
                Div(
                    UkIcon(icon=icon, cls="shrink-0"),
                    Div(
                        DivHStacked(
                            button,
                            *controls,
                            cls="aeozdash-admin-action-controls",
                        ),
                        Div(status, cls="aeozdash-admin-action-status"),
                        cls="aeozdash-admin-action-content",
                    ),
                    cls="aeozdash-admin-action-row",
                ),
                cls="list-none aeozdash-admin-action-summary",
            ),
            P(details, cls="aeozdash-admin-action-description"),
        ),
    )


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
    import_file_path = next((f for f in config_files() if f.name == import_file_name), None)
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


def _restore_from_upload(aeoz: AeozClient, data: dict) -> FT:
    """Restore the whole configuration from uploaded JSON content."""
    try:
        imported = json.loads(data.get("restore_content") or "")
        if not isinstance(imported, dict):
            raise ValueError(tr("The configuration file must contain a JSON object"))
        password = data.get("restore_password") or ""
        if password:
            imported["password"] = password
        result = aeoz.restore_config(imported)
    except AeozClientError as exc:
        return client_error(tr("Can not restore configuration on the AEOZ application"), exc)
    except (ValueError, json.JSONDecodeError) as exc:
        return Error(tr("Can not restore configuration: {error}", error=exc))
    details = []
    for key, label in (
        ("missing_secrets", tr("Secrets to enter again")),
        ("unknown_settings", tr("Unknown settings left out")),
        ("unusable_settings", tr("Settings not usable on this system")),
    ):
        values = result.get(key) or []
        if values:
            details.append(f"{label}: {', '.join(values)}")
    backup_id = result.get("backup_id")
    if backup_id:
        details.append(tr("Previous configuration backup: {backup_id}", backup_id=backup_id))
    if not result.get("saved", False):
        details.append(tr("Save the restored configuration to keep it after restart."))
    return Success("; ".join(details) if details else tr("Configuration restored"))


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
            _admin_action_card(
                ConfigButton(
                    tr("Clear all"),
                    cls="aeozdash-admin-action-button",
                    hx_swap="innerHTML",
                    **action_attrs(PAGE_PATH, "clear", category=category),
                ),
                tr("Clear all cache files on the AEOZ application."),
                status_of(data, status, "clear"),
            ),
            _admin_action_card(
                ConfigButton(
                    tr("Clear expired"),
                    cls="aeozdash-admin-action-button",
                    hx_swap="innerHTML",
                    **action_attrs(PAGE_PATH, "clear-expired", category=category),
                ),
                tr("Clear expired cache files on the AEOZ application."),
                status_of(data, status, "clear-expired"),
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
        "restore_from_upload": lambda data: _restore_from_upload(aeoz, data),
    }
    status = dispatch(data, table, category)

    # Update for display, in case we added a new file before
    import_from_file_names = [f.name for f in config_files()]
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
            _admin_action_card(
                ConfigButton(
                    tr("Save to file"),
                    cls="aeozdash-admin-action-button",
                    hx_swap="innerHTML",
                    **action_attrs(PAGE_PATH, "save_to_file", category=category),
                ),
                tr(
                    "Save actual configuration to '{path}' on the AEOZ application.",
                    path=config_file_path,
                ),
                status_of(data, status, "save_to_file"),
            ),
            _admin_action_card(
                ConfigButton(
                    tr("Revert to backup"),
                    cls="aeozdash-admin-action-button",
                    hx_swap="innerHTML",
                    **action_attrs(
                        PAGE_PATH,
                        "revert_to_backup",
                        category=category,
                        js={"backup_metadata": _input_value_js("selected_backup_metadata")},
                    ),
                ),
                tr("Revert configuration to a backup on the AEOZ application."),
                status_of(data, status, "revert_to_backup"),
                Select(
                    *Options(*revert_to_backup_metadata_list),
                    id="backup_metadata",
                    name="selected_backup_metadata",
                    cls="w-auto aeozdash-admin-action-control",
                    placeholder=tr("Select backup"),
                ),
            ),
            _admin_action_card(
                ConfigButton(
                    tr("Export to file"),
                    cls="aeozdash-admin-action-button",
                    hx_swap="innerHTML",
                    **action_attrs(
                        PAGE_PATH,
                        "export_to_file",
                        category=category,
                        js={"export_to_file_tag": _input_value_js("chosen_export_file_tag")},
                    ),
                ),
                tr(
                    "Export actual configuration to '{name}' on '{host}'.",
                    name="eos_config_" + export_to_file_next_tag + ".json",
                    host=aeozdash_hostname,
                ),
                status_of(data, status, "export_to_file"),
                DivHStacked(
                    P("'eos_config_"),
                    Input(
                        id="export_file_tag",
                        name="chosen_export_file_tag",
                        value=export_to_file_next_tag,
                        cls="w-auto aeozdash-admin-file-tag",
                    ),
                    P(".json'"),
                    cls="aeozdash-admin-filename",
                ),
            ),
            _admin_action_card(
                ConfigButton(
                    tr("Merge settings from file"),
                    cls="aeozdash-admin-action-button",
                    hx_swap="innerHTML",
                    **action_attrs(
                        PAGE_PATH,
                        "import_from_file",
                        category=category,
                        js={"import_file_name": _input_value_js("selected_import_file_name")},
                    ),
                ),
                tr(
                    "Merge settings from a config file on '{host}'. Settings that are not in the file stay as they are.",
                    host=aeozdash_hostname,
                ),
                status_of(data, status, "import_from_file"),
                Select(
                    *Options(*import_from_file_names),
                    id="import_file_name",
                    name="selected_import_file_name",
                    cls="w-auto aeozdash-admin-action-control",
                    placeholder=tr("Select file"),
                ),
            ),
            _admin_action_card(
                ButtonLink(
                    tr("Download shareable configuration"),
                    href="/aeozdash/admin/config/export",
                ),
                tr(
                    "The shareable file masks secrets and sensitive URL parts. Full backups "
                    "are available only when enabled in the AEOZ application environment."
                ),
                None,
                ButtonLink(
                    tr("Download full backup"),
                    href="/aeozdash/admin/config/export/secrets",
                ),
                Form(
                    Input(
                        type="password",
                        name="password",
                        required=True,
                        minlength=PASSWORD_MIN_LENGTH,
                        autocomplete="new-password",
                        aria_label=tr("Backup password"),
                        placeholder=tr("Backup password"),
                    ),
                    Button(
                        tr("Download encrypted backup"),
                        type="submit",
                        cls="justify-self-start",
                    ),
                    action="/aeozdash/admin/config/export/secrets",
                    method="post",
                    hx_boost="false",
                    cls="grid gap-3 md:grid-cols-2 aeozdash-admin-action-control",
                ),
                icon="download",
            ),
            _admin_action_card(
                ConfigButton(
                    tr("Restore from upload"),
                    cls="aeozdash-admin-action-button",
                    hx_confirm=tr(
                        "Replace the whole configuration by the uploaded file? "
                        "Settings and devices not in the file will be removed."
                    ),
                    **action_attrs(
                        PAGE_PATH,
                        "restore_from_upload",
                        category=category,
                        js={
                            "restore_content": "document.getElementById('restore_config_content').value",
                            "restore_password": "document.getElementById('restore_config_password').value",
                        },
                    ),
                ),
                tr(
                    "Replace the configuration from a shareable file, full backup or "
                    "AEOZ configuration file. Check the restore report for secrets to enter again."
                ),
                status_of(data, status, "restore_from_upload"),
                Input(
                    type="file",
                    id="restore_config_file",
                    accept=".json,application/json",
                    aria_label=tr("Select configuration file"),
                    cls="w-auto aeozdash-admin-action-control",
                    onchange=(
                        "const t=document.getElementById('restore_config_content'); "
                        "const f=this.files[0]; t.value=''; "
                        "if(f) f.text().then(x=>{if(this.files[0]===f)t.value=x;});"
                    ),
                ),
                Input(
                    type="password",
                    id="restore_config_password",
                    autocomplete="off",
                    placeholder=tr("Password, if encrypted"),
                    aria_label=tr("Password, if encrypted"),
                    cls="w-auto aeozdash-admin-action-control",
                ),
                TextArea(id="restore_config_content", hidden=True),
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

    table = {
        "vacuum": lambda data: _vacuum_database(aeoz),
        "add_pv_module": lambda data: _save_local_pv_module(aeoz, data),
        "update_pv_module": lambda data: _save_local_pv_module(aeoz, data, update=True),
        "delete_pv_module": lambda data: _delete_local_pv_module(aeoz, data),
    }
    status = dispatch(data, table, category)
    try:
        modules = aeoz.local_pv_modules()
        planes = aeoz.config_value("pvforecast.planes") or []
    except AeozClientError as e:
        modules = []
        module_error: Optional[FT] = client_error(
            tr("Can not retrieve local PV modules from the AEOZ application"), e
        )
        planes = []
    else:
        module_error = None

    module_cards: list[FT] = []
    if module_error:
        module_cards.append(module_error)
    elif not modules:
        module_cards.append(P(tr("No local PV module entries.")))
    for module in modules:
        identifier = str(module["cec_identifier"])
        rated_power = module.get("stc_w")
        if rated_power is None and module.get("v_mp_ref") and module.get("i_mp_ref"):
            rated_power = module["v_mp_ref"] * module["i_mp_ref"]
        power_label = (
            tr("{power:.0f} W", power=float(rated_power)) if rated_power else tr("power missing")
        )
        users = [
            str(plane.get("name") or tr("Plane {number}", number=index + 1))
            for index, plane in enumerate(planes)
            if isinstance(plane, dict) and plane.get("module_model") == identifier
        ]
        delete_confirmation = tr(
            "Remove '{name}' from this AEOZ application's local CEC data?", name=identifier
        )
        if users:
            delete_confirmation += " " + tr("It is selected on: {planes}.", planes=", ".join(users))
        module_cards.append(
            Details(
                Summary(
                    f"{identifier} · {power_label}"
                    + (
                        " · " + tr("ready for PVLib")
                        if module.get("cec_parameters")
                        else " · " + tr("peak power only")
                    )
                ),
                PVModuleDataForm(
                    "update_pv_module",
                    PAGE_PATH,
                    entry=module,
                    identifier=identifier,
                    category=category,
                ),
                Form(
                    HiddenInput(name="identifier", value=identifier),
                    Button(
                        tr("Remove module"),
                        type="submit",
                        cls=ButtonT.destructive,
                        hx_confirm=delete_confirmation,
                        **action_attrs(PAGE_PATH, "delete_pv_module", category=category),
                    ),
                ),
                cls="border rounded-md px-3 py-2 space-y-2",
            )
        )

    return (
        category,
        [
            unknown_status(data, status, table),
            _admin_action_card(
                ConfigButton(
                    tr("Vacuum"),
                    cls="aeozdash-admin-action-button",
                    hx_swap="innerHTML",
                    **action_attrs(PAGE_PATH, "vacuum", category=category),
                ),
                tr("Remove old data records from database on the AEOZ application."),
                status_of(data, status, "vacuum"),
            ),
            Card(
                H3(tr("Local PV modules")),
                P(
                    tr(
                        "Entries are stored on this AEOZ application and are available to all "
                        "PV planes here."
                    )
                ),
                *module_cards,
                PVModuleDataForm("add_pv_module", PAGE_PATH, category=category),
                header=H3(tr("Local PV module extension")),
            ),
        ],
    )


def _save_local_pv_module(aeoz: AeozClient, data: dict, update: bool = False) -> FT:
    """Save a JSON PV module entry from the Admin page."""
    try:
        document = json.loads(str(data.get("module_json", "")))
        if not isinstance(document, dict):
            raise ValueError(tr("The module data must be one JSON object."))
        if update:
            identifier = str(data.get("identifier", ""))
            result = aeoz.update_local_pv_module(identifier, document)
        else:
            result = aeoz.save_local_pv_module(document)
    except (json.JSONDecodeError, ValueError) as e:
        return Error(tr("Module data is not valid JSON: {detail}", detail=str(e)))
    except AeozClientError as e:
        return client_error(tr("Can not save the local PV module"), e)
    return Success(
        tr(
            "Saved local PV module '{name}' ({status}).",
            name=result.get("cec_identifier", ""),
            status=tr("ready for PVLib") if result.get("cec_parameters") else tr("peak power only"),
        )
    )


def _delete_local_pv_module(aeoz: AeozClient, data: dict) -> FT:
    """Delete a local PV module after the browser confirmation."""
    identifier = str(data.get("identifier", ""))
    try:
        aeoz.delete_local_pv_module(identifier)
    except AeozClientError as e:
        return client_error(tr("Can not remove local PV module '{name}'", name=identifier), e)
    return Success(tr("Removed local PV module '{name}'.", name=identifier))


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

    @app.post("/aeozdash/admin/restart")
    def post_aeozdash_restart() -> HTMLResponse:
        """Acknowledge a local AEOZdash restart and replace this process after the response."""
        return HTMLResponse(
            to_xml(Div(Success(tr("AEOZdash restart requested.")), id="aeozdash-restart-status")),
            background=BackgroundTask(_restart_aeozdash_process),
        )

    def download(*, secrets: bool, password: Optional[str] = None) -> Response:
        """Forward a download without caching its contents."""
        try:
            exported = services.aeoz.config_export(secrets=secrets, password=password)
        except AeozClientError as exc:
            return Response(str(exc), status_code=exc.status_code or 502, media_type="text/plain")
        return Response(
            exported.content,
            status_code=exported.status_code,
            media_type="application/json",
            headers={
                "Content-Disposition": exported.headers.get(
                    "Content-Disposition", 'attachment; filename="aeoz_config.json"'
                ),
                "Cache-Control": "no-store",
            },
        )

    @app.get("/aeozdash/admin/config/export")
    def get_aeozdash_config_export() -> Response:
        """Download a shareable configuration."""
        return download(secrets=False)

    @app.get("/aeozdash/admin/config/export/secrets")
    def get_aeozdash_config_export_secrets() -> Response:
        """Download a full configuration backup."""
        return download(secrets=True)

    @app.post("/aeozdash/admin/config/export/secrets")
    async def post_aeozdash_config_export_secrets(request: Request) -> Response:
        """Download an encrypted backup using the password from the form body."""
        form = await request.form()
        password = form.get("password")
        if not isinstance(password, str) or len(password) < PASSWORD_MIN_LENGTH:
            return Response(tr("Backup password is too short"), status_code=400)
        return download(secrets=True, password=password)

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
