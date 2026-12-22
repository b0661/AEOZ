"""Admin UI components for AEOZdash.

This module provides functions to generate administrative UI components
for AEOZdash.
"""

import json
import re
from typing import Any, Optional, Union

from fasthtml.common import A, Option, Select, Table, Tbody, Td, Th, Thead, Tr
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
from aeoz.applications.aeozdash.translation import N_, SOURCE_LANGUAGE, tr, trn
from aeoz.applications.aeozdash.translationcoverage import (
    LanguageCoverage,
    MissingText,
    language_coverage,
    missing_texts,
)
from aeoz.utils.datetimeutil import to_datetime

# Tag in the name of an exported configuration file, it must not lead to another directory
EXPORT_FILE_TAG = re.compile(r"[\w .-]+")

# Headings of the categories of the Admin page, by category
CATEGORY_TITLES = {
    "cache": N_("Cache"),
    "configuration": N_("Configuration"),
    "database": N_("Database"),
    "translations": N_("Translations"),
}

# Where translators find help and send their work (docs/develop/translation.md)
TRANSLATION_GUIDE_URL = "https://aeoz.readthedocs.io/en/latest/develop/translation.html"
TRANSLATION_ISSUE_URL = "https://github.com/b0661/AEOZ/issues/new?template=translation.yml"

# Rows of the missing texts table at most; the downloads have all texts
MISSING_TEXTS_SHOWN = 200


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
    aeozdash_hostname = tr("AEOZdash server")

    category = "cache"

    status_clear = (None,)
    status_clear_expired = (None,)
    if data and data.get("category", None) == category:
        # This data is for us
        if data["action"] == "clear":
            # Clear all cache files
            try:
                aeoz.clear_cache()
                status_clear = Success(tr("Cleared all cache files on the AEOZ application"))
            except AeozClientError as e:
                status_clear = Error(
                    tr("Can not clear all cache files on the AEOZ application: {error}", error=e)
                )
        elif data["action"] == "clear-expired":
            # Clear expired cache files
            try:
                aeoz.clear_expired_cache()
                status_clear_expired = Success(
                    tr("Cleared expired cache files on the AEOZ application")
                )
            except AeozClientError as e:
                status_clear_expired = Error(
                    tr(
                        "Can not clear expired cache files on the AEOZ application: {error}",
                        error=e,
                    )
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
                                    tr("Clear all"),
                                    hx_post=request_url_for("/aeozdash/admin"),
                                    hx_target="#page-content",
                                    hx_swap="innerHTML",
                                    hx_vals='{"category": "cache", "action": "clear"}',
                                ),
                                P(tr("cache files on the AEOZ application")),
                            ),
                            status_clear,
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
                                    hx_post=request_url_for("/aeozdash/admin"),
                                    hx_target="#page-content",
                                    hx_swap="innerHTML",
                                    hx_vals='{"category": "cache", "action": "clear-expired"}',
                                ),
                                P(tr("cache files on the AEOZ application")),
                            ),
                            status_clear_expired,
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
                    tr(
                        "Saved configuration to '{path}' on the AEOZ application",
                        path=config_file_path,
                    )
                )
            except AeozClientError as e:
                status = Error(
                    tr(
                        "Can not save actual config to file on the AEOZ application: {error}",
                        error=e,
                    )
                )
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
                            tr(
                                "Reverted configuration to backup `{backup_id}` on the AEOZ "
                                "application",
                                backup_id=backup_id,
                            )
                        )
                    except AeozClientError as e:
                        revert_to_backup_status = Error(
                            tr(
                                "Can not revert to backup `{backup_id}` on the AEOZ application: "
                                "{error}",
                                backup_id=backup_id,
                                error=e,
                            )
                        )
                else:
                    revert_to_backup_status = Error(
                        tr(
                            "Can not revert to backup on the AEOZ application: Invalid backup "
                            "datetime {date_time}",
                            date_time=date_time,
                        )
                    )
            else:
                revert_to_backup_status = Error(
                    tr(
                        "Can not revert to backup configuration on the AEOZ application: No "
                        "backup selected"
                    )
                )
        elif data["action"] == "export_to_file":
            # Export current configuration to file
            export_to_file_tag = data.get("export_to_file_tag") or export_to_file_next_tag
            export_to_file_path = export_import_directory.joinpath(
                f"eos_config_{export_to_file_tag}.json"
            )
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
                export_to_file_status = Success(
                    tr(
                        "Exported to '{path}' on '{host}'",
                        path=export_to_file_path,
                        host=aeozdash_hostname,
                    )
                )
            except Exception as e:
                export_to_file_status = Error(
                    tr(
                        "Can not export actual config to '{path}' on '{host}': {error}",
                        path=export_to_file_path,
                        host=aeozdash_hostname,
                        error=e,
                    )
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
                        tr(
                            "Config imported from '{path}' on '{host}'",
                            path=import_file_path,
                            host=aeozdash_hostname,
                        )
                    )
                except Exception as e:
                    import_from_file_status = Error(
                        tr(
                            "Can not import config from '{name}' on '{host}': {error}",
                            name=import_file_name,
                            host=aeozdash_hostname,
                            error=e,
                        )
                    )
            else:
                import_from_file_status = Error(
                    tr(
                        "Can not import config from '{name}', not found in '{directory}' on "
                        "'{host}'",
                        name=import_file_name,
                        directory=export_import_directory,
                        host=aeozdash_hostname,
                    )
                )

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
            Card(
                Details(
                    Summary(
                        Grid(
                            DivHStacked(
                                UkIcon(icon="play"),
                                ConfigButton(
                                    tr("Save to file"),
                                    hx_post=request_url_for("/aeozdash/admin"),
                                    hx_target="#page-content",
                                    hx_swap="innerHTML",
                                    hx_vals='{"category": "configuration", "action": "save_to_file"}',
                                ),
                                P(tr("'{path}' on the AEOZ application", path=config_file_path)),
                            ),
                            status,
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
                                    placeholder=tr("Select backup"),
                                ),
                            ),
                            revert_to_backup_status,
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
                                    placeholder=tr("Select file"),
                                ),
                            ),
                            import_from_file_status,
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
    aeozdash_hostname = tr("AEOZdash server")

    category = "database"

    status_vacuum = (None,)
    if data and data.get("category", None) == category:
        # This data is for us
        if data["action"] == "vacuum":
            # Remove old records from database
            try:
                aeoz.vacuum_database()
                status_vacuum = Success(
                    tr("Removed old data records from database on the AEOZ application")
                )
            except AeozClientError as e:
                status_vacuum = Error(
                    tr(
                        "Can not remove old data records from database on the AEOZ "
                        "application: {error}",
                        error=e,
                    )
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
                                    tr("Vacuum"),
                                    hx_post=request_url_for("/aeozdash/admin"),
                                    hx_target="#page-content",
                                    hx_swap="innerHTML",
                                    hx_vals='{"category": "database", "action": "vacuum"}',
                                ),
                                P(
                                    tr(
                                        "Remove old data records from database on the AEOZ application"
                                    )
                                ),
                            ),
                            status_vacuum,
                        ),
                        cls="list-none",
                    ),
                    P(tr("Remove old data records from database on the AEOZ application.")),
                ),
            ),
        ],
    )


def _coverage_row(coverage: LanguageCoverage) -> Tr:
    """One language of the translation coverage table, with the download of its catalogue."""
    if coverage.code == SOURCE_LANGUAGE:
        download = A(
            "aeozdash.pot",
            href=request_url_for("/aeozdash/translations/aeozdash.pot"),
            download=True,
        )
        state = tr("source language")
    else:
        download = A(
            f"{coverage.code}.po",
            href=request_url_for(f"/aeozdash/translations/{coverage.code}.po"),
            download=True,
        )
        state = (
            trn("{n} guess needs a check", "{n} guesses need a check", coverage.fuzzy)
            if coverage.fuzzy
            else ""
        )
    return Tr(
        Td(f"{coverage.name} ({coverage.code})"),
        Td(
            tr(
                "{translated} of {total} ({percent} %)",
                translated=coverage.translated,
                total=coverage.total,
                percent=coverage.percent,
            )
        ),
        Td(state),
        Td(download),
    )


def _missing_row(text: MissingText) -> Tr:
    """One untranslated or fuzzy text of the missing texts table."""
    source: list[Any] = [P(text.singular, cls="whitespace-pre-wrap")]
    if text.plural is not None:
        source.append(P(text.plural, cls="whitespace-pre-wrap text-muted-foreground"))
    return Tr(
        Td(*source),
        Td(P(text.guess, cls="whitespace-pre-wrap") if text.guess else ""),
        Td(", ".join(text.files)),
        Td(text.comment),
    )


def MissingTexts(code: str) -> Div:
    """The texts a language has no translation for yet, at most ``MISSING_TEXTS_SHOWN``.

    Args:
        code: Code of a shipped language.

    Returns:
        The table, or a note that all texts are translated.
    """
    missing = missing_texts(code)
    if not missing:
        return Div(P(tr("All texts are translated.")))
    shown = missing[:MISSING_TEXTS_SHOWN]
    rows: list[Any] = [
        Div(
            Table(
                Thead(
                    Tr(
                        Th(tr("English text")),
                        Th(tr("Guess to check")),
                        Th(tr("Used in")),
                        Th(tr("Comment")),
                    )
                ),
                Tbody(*(_missing_row(text) for text in shown)),
                cls="text-xs",
            ),
            cls="overflow-x-auto",
        )
    ]
    if len(missing) > len(shown):
        rows.append(
            P(
                trn(
                    "{n} more text is not shown: download the catalogue for all of them.",
                    "{n} more texts are not shown: download the catalogue for all of them.",
                    len(missing) - len(shown),
                ),
                cls="text-sm",
            )
        )
    return Div(*rows, cls="space-y-2")


def AdminTranslations(data: Optional[dict]) -> tuple[str, list[Card]]:
    """Creates the cards that show how far each language of AEOZdash is translated.

    Read-only: the catalogues are only shown and offered for download (ADR 0021).

    Args:
        data: Incoming data; ``{"category": "translations", "action": "missing",
            "language": <code>}`` selects the language of the missing texts.

    Returns:
        The category and its cards.
    """
    category = "translations"
    coverage = language_coverage()
    translatable = [entry.code for entry in coverage if entry.code != SOURCE_LANGUAGE]
    selected = translatable[0] if translatable else SOURCE_LANGUAGE
    requested = data is not None and data.get("category") == category
    if requested and data is not None and data.get("language") in translatable:
        selected = str(data["language"])

    coverage_card = Card(
        Details(
            Summary(
                DivHStacked(
                    UkIcon(icon="languages"),
                    P(
                        tr(
                            "Languages: {languages}",
                            languages=", ".join(
                                f"{entry.name} {entry.percent} %" for entry in coverage
                            ),
                        )
                    ),
                ),
                cls="list-none",
            ),
            Div(
                Table(
                    Thead(
                        Tr(
                            Th(tr("Language")),
                            Th(tr("Translated")),
                            Th(tr("State")),
                            Th(tr("Download")),
                        )
                    ),
                    Tbody(*(_coverage_row(entry) for entry in coverage)),
                    cls="text-sm",
                ),
                cls="overflow-x-auto",
            ),
            P(
                tr(
                    "Translations are edited outside AEOZdash: download a catalogue, translate "
                    "it with a gettext editor such as Poedit and send it back."
                ),
                " ",
                A(tr("Translation guide"), href=TRANSLATION_GUIDE_URL, target="_blank"),
                " · ",
                A(tr("Send a translation"), href=TRANSLATION_ISSUE_URL, target="_blank"),
                cls="text-sm",
            ),
        ),
    )
    cards = [coverage_card]
    if translatable:
        cards.append(
            Card(
                Details(
                    Summary(
                        DivHStacked(
                            UkIcon(icon="list-todo"),
                            P(tr("Texts without translation")),
                        ),
                        cls="list-none",
                    ),
                    Div(
                        Select(
                            *(
                                Option(
                                    f"{entry.name} ({entry.code})",
                                    value=entry.code,
                                    selected=entry.code == selected,
                                )
                                for entry in coverage
                                if entry.code != SOURCE_LANGUAGE
                            ),
                            name="language",
                            cls="border rounded px-3 py-2 mr-2",
                            aria_label=tr("Language"),
                            hx_post=request_url_for("/aeozdash/admin"),
                            hx_trigger="change",
                            hx_target="#page-content",
                            hx_swap="innerHTML",
                            hx_vals='{"category": "translations", "action": "missing"}',
                        ),
                        MissingTexts(selected),
                        cls="space-y-2",
                    ),
                    open=requested,
                ),
            )
        )
    return category, cards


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
        return Error(
            tr(
                "Can not retrieve configuration from {url}: {error}",
                url=aeoz.base_url,
                error=e,
            )
        )

    rows = []
    last_category = ""
    for category, admin in [
        AdminCache(aeoz, data, config),
        AdminConfig(aeoz, data, config, config_backup),
        AdminDatabase(aeoz, data, config),
        AdminTranslations(data),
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
