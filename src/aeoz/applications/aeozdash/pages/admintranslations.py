"""The translation cards of the category "AEOZdash configuration" of the Admin page (#78, #81, #83).

Shows how far each language of AEOZdash is translated and lets translators translate in a form.
Saving keeps the texts in the catalogue of the user, in the user data directory of AEOZdash, and
AEOZdash shows them at once. The packaged catalogues change only by GitHub: translators share
their catalogue in an issue, or download it (ADR 0021).
"""

import asyncio
import gettext
from typing import Any, Optional
from urllib.parse import urlencode

from babel import Locale
from babel.messages.catalog import Catalog
from starlette.datastructures import UploadFile
from starlette.requests import Request
from starlette.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    Response,
)
from starlette.routing import Route

from aeoz.applications.aeozdash.components.action import action_vals
from aeoz.applications.aeozdash.components.html import (
    A,
    Button,
    ButtonLink,
    ButtonT,
    Card,
    CheckboxX,
    Details,
    Div,
    DivHStacked,
    FastHTML,
    Form,
    FormLabel,
    HiddenInput,
    Input,
    Option,
    P,
    Script,
    Select,
    Summary,
    Table,
    Tbody,
    Td,
    TextArea,
    Th,
    Thead,
    Tr,
    UkIcon,
    to_xml,
)
from aeoz.applications.aeozdash.components.widgets import Error, Success
from aeoz.applications.aeozdash.context import request_url_for
from aeoz.applications.aeozdash.pages.adminaeozdashconfig import (
    AEOZDASH_CONFIGURATION_CATEGORY,
)
from aeoz.applications.aeozdash.pageservices import PageServices
from aeoz.applications.aeozdash.translation import (
    SOURCE_LANGUAGE,
    language_name,
    tr,
    trn,
)
from aeoz.applications.aeozdash.translationcoverage import (
    UPLOAD_MAX_BYTES,
    FormText,
    LanguageCoverage,
    TranslatorInputError,
    build_catalogue,
    catalogue_files,
    check_language,
    delete_user_catalogue,
    entered_catalogue,
    entered_texts,
    fits_placeholders,
    form_texts,
    import_user_catalogue,
    language_coverage,
    packaged_catalogue,
    save_user_catalogue,
    user_catalogue_path,
    user_languages,
)

# Fields of a translation form with all texts: a few per text, of about 500 texts
TRANSLATION_FORM_MAX_FIELDS = 10000

GETTEXT_MEDIA_TYPE = "text/x-gettext; charset=utf-8"

#: Where translators find help and send their work (docs/develop/translation.md).
TRANSLATION_GUIDE_URL = "https://aeoz.readthedocs.io/en/latest/develop/translation.html"
TRANSLATION_ISSUE_URL = "https://github.com/b0661/AEOZ/issues/new?template=translation.yml"

# Sharing a translation: a new issue with the translation form (.github/ISSUE_TEMPLATE/
# translation.yml), filled in through URL parameters (one per form field id), like sharing a
# profile.
SHARE_ISSUE_URL = "https://github.com/b0661/AEOZ/issues/new"
SHARE_ISSUE_TEMPLATE = "translation.yml"
# Option of the "kind" field of the issue form for a shared catalogue
SHARE_ISSUE_KIND = "New or improved translations (catalogue attached)"
# Longer URLs are not reliably accepted by GitHub; the catalogue is then attached by hand.
SHARE_URL_MAX_LENGTH = 8000

#: GitHub web editor of a packaged catalogue; it forks the repository and opens a pull request.
GITHUB_EDIT_URL = (
    "https://github.com/b0661/AEOZ/edit/main/src/aeoz/applications/aeozdash/translations/{file}"
)

#: Element the controls of the translation form replace.
TRANSLATION_FORM_ID = "translation-form"
# The form of the texts; the controls send its fields along, so their answers keep them
TRANSLATION_TEXTS_ID = "translation-texts"

# Checks the placeholders of a translation while it is typed, with the rule of
# translationcoverage.fits_placeholders(), and clears "needs check" of an edited text.
TRANSLATION_FORM_SCRIPT = """
(() => {
    if (window.aeozdashTranslationCheck) return;
    window.aeozdashTranslationCheck = true;
    const pattern = /\\{([A-Za-z_][A-Za-z0-9_]*)[^{}]*\\}/g;
    const same = (a, b) => a.size === b.size && [...a].every((x) => b.has(x));
    document.addEventListener("input", (event) => {
        const field = event.target.closest("[data-placeholders]");
        if (!field) return;
        const expected = new Set(field.dataset.placeholders.split(" ").filter(Boolean));
        const found = new Set([...field.value.matchAll(pattern)].map((match) => match[1]));
        const withoutN = new Set([...expected].filter((name) => name !== "n"));
        const fits = !field.value || same(found, expected)
            || (field.dataset.plural === "true" && same(found, withoutN));
        field.classList.toggle("uk-form-danger", !fits);
        field.setAttribute("aria-invalid", fits ? "false" : "true");
        field.title = fits ? "" : field.dataset.placeholderError;
        const check = field.closest("tr")?.querySelector("[data-needs-check]");
        if (check) check.checked = false;
    });
    // Entered texts belong to their language: ask before a control drops them. Capture
    // listeners run before htmx and stop the event when the translator cancels.
    const entered = (texts) => texts.dataset.entered === "true"
        || [...texts.querySelectorAll("input[type=text], textarea")]
            .some((field) => field.value !== field.defaultValue)
        || [...texts.querySelectorAll("input[type=checkbox]")]
            .some((box) => box.checked !== box.defaultChecked);
    const keep = (event, select) => {
        const texts = document.getElementById("translation-texts");
        const controls = event.target.closest?.("[data-confirm-switch]");
        if (!texts || !controls) return;
        if (select && select.value === texts.dataset.language) return;
        if (!entered(texts) || window.confirm(controls.dataset.confirmSwitch)) return;
        event.preventDefault();
        event.stopImmediatePropagation();
        if (select) select.value = texts.dataset.language;
    };
    document.addEventListener("change", (event) => {
        if (event.target.matches?.("select[name=language]")) keep(event, event.target);
    }, true);
    document.addEventListener("submit", (event) => keep(event, null), true);
})();
"""


def _download_link(file: str) -> A:
    """Download of the template or a catalogue."""
    return A(file, href=request_url_for(f"/aeozdash/translations/{file}"), download=True)


def _coverage_row(coverage: LanguageCoverage) -> Tr:
    """One language of the coverage table, with the download and the GitHub editor."""
    if coverage.code == SOURCE_LANGUAGE:
        return Tr(
            Td(f"{coverage.name} ({coverage.code})"),
            Td(tr("source language")),
            Td(""),
            Td(_download_link("aeozdash.pot")),
        )
    file = f"{coverage.code}.po"
    state = []
    if coverage.fuzzy:
        state.append(trn("{n} guess needs a check", "{n} guesses need a check", coverage.fuzzy))
    if coverage.changed:
        state.append(trn("{n} text of yours", "{n} texts of yours", coverage.changed))
    links: list[Any] = [_download_link(file)]
    if coverage.packaged:
        links += [
            " · ",
            A(
                tr("Edit on GitHub"),
                href=GITHUB_EDIT_URL.format(file=file),
                target="_blank",
                rel="noopener noreferrer",
            ),
        ]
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
        Td(", ".join(state)),
        Td(*links),
    )


def CoverageCard(coverage: list[LanguageCoverage]) -> Card:
    """The card that lists each language with its share of translated texts."""
    return Card(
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
                    "Translate in the card below: AEOZdash shows the texts you save at once. Share "
                    "them on GitHub so that AEOZ ships them, or edit a catalogue with GitHub's web "
                    "editor or a gettext editor such as Poedit."
                ),
                " ",
                A(tr("Translation guide"), href=TRANSLATION_GUIDE_URL, target="_blank"),
                " · ",
                A(tr("Send a translation"), href=TRANSLATION_ISSUE_URL, target="_blank"),
                cls="text-sm",
            ),
        ),
    )


def _plural_examples(code: str) -> list[int]:
    """A number for each plural form of a language, e.g. ``[1, 2, 5]``, to label its fields."""
    catalog = packaged_catalogue(code)
    choose = gettext.c2py(catalog.plural_expr)
    # Small numbers first; some forms only apply to large round ones, e.g. French "1 000 000"
    candidates = [*range(1000), *(10**power for power in range(3, 10))]
    return [
        next((n for n in candidates if choose(n) == form), form)
        for form in range(catalog.num_plurals)
    ]


def _field(text: FormText, form: int, value: str, plural: bool) -> Any:
    """The input field of one form of a translation."""
    sources = (text.singular,) if text.plural is None else (text.singular, text.plural)
    names = ", ".join(f"{{{name}}}" for name in text.placeholders)
    attributes: dict[str, Any] = {
        "name": f"t{text.index}_{form}",
        "data_placeholders": " ".join(text.placeholders),
        "data_plural": "true" if plural else "false",
        "data_placeholder_error": tr("Keep the placeholders {names}.", names=names),
        "aria_label": tr("Translation"),
        "cls": "w-full",
    }
    if not fits_placeholders(sources, value):
        attributes["cls"] += " uk-form-danger"
        attributes["aria_invalid"] = "true"
        attributes["title"] = attributes["data_placeholder_error"]
    if text.multiline:
        return TextArea(
            value, rows=min(12, value.count("\n") + text.singular.count("\n") + 2), **attributes
        )
    return Input(type="text", value=value, **attributes)


def _text_row(text: FormText, examples: list[int]) -> Tr:
    """One text of the translation form: English, translation fields, "needs check", origin."""
    source: list[Any] = [P(text.singular, cls="whitespace-pre-wrap")]
    if text.plural is not None:
        source.append(P(text.plural, cls="whitespace-pre-wrap text-muted-foreground"))
    if text.plural is None:
        fields: list[Any] = [_field(text, 0, text.forms[0], plural=False)]
    else:
        fields = [
            FormLabel(
                P(tr("n = {n}", n=example), cls="text-xs text-muted-foreground"),
                _field(text, form, value, plural=True),
            )
            for form, (value, example) in enumerate(zip(text.forms, examples))
        ]
    origin: list[Any] = [P(", ".join(text.files), cls="text-xs")]
    if text.comment:
        origin.append(P(text.comment, cls="text-xs text-muted-foreground"))
    return Tr(
        Td(*source, cls="align-top"),
        Td(*fields, cls="align-top space-y-1"),
        Td(
            CheckboxX(
                name=f"t{text.index}_check",
                checked=text.needs_check,
                data_needs_check="true",
                aria_label=tr("Needs a check"),
            ),
            cls="align-top text-center",
        ),
        Td(*origin, cls="align-top"),
    )


def _controls(code: str, shipped: list[str], show_all: bool) -> Div:
    """The controls of the translation form: language, all texts, new language, import."""
    target = {
        "hx_post": request_url_for("/aeozdash/translations"),
        "hx_target": f"#{TRANSLATION_FORM_ID}",
        "hx_swap": "outerHTML",
        "hx_include": f"#{TRANSLATION_TEXTS_ID}, #{TRANSLATION_FORM_ID} [name=show_all]",
    }
    codes = shipped if code in shipped else [*shipped, code]
    return Div(
        Form(
            HiddenInput(name="action", value="show"),
            Select(
                *(
                    Option(f"{language_name(each)} ({each})", value=each, selected=each == code)
                    for each in codes
                ),
                name="language",
                aria_label=tr("Language"),
                cls="w-auto",
            ),
            FormLabel(
                CheckboxX(name="show_all", value="true", checked=show_all),
                " ",
                tr("Show all texts"),
            ),
            hx_trigger="change",
            # A change while the answer to the previous one is still loading replaces that
            # request: queued, it would run after the answer swapped this form out, and get lost.
            hx_sync="replace",
            cls="flex flex-wrap items-center gap-3",
            **target,
        ),
        Form(
            HiddenInput(name="action", value="new"),
            Input(
                type="text",
                name="language",
                placeholder=tr("Language code, e.g. fr"),
                aria_label=tr("Language code"),
                cls="w-40",
            ),
            Button(tr("Start a new language"), type="submit", cls=ButtonT.default),
            cls="flex flex-wrap items-center gap-3",
            **target,
        ),
        Form(
            HiddenInput(name="action", value="import"),
            Input(
                type="file",
                name="catalogue",
                accept=".po",
                aria_label=tr("Catalogue file"),
                cls="w-auto",
            ),
            Button(tr("Import a file"), type="submit", cls=ButtonT.default),
            hx_encoding="multipart/form-data",
            cls="flex flex-wrap items-center gap-3",
            **target,
        ),
        data_confirm_switch=tr("Leave the texts you entered? Texts you did not save are lost."),
        cls="space-y-2",
    )


def share_issue_url(code: str, catalogue: str) -> tuple[str, bool]:
    """The URL of a new GitHub issue that shares the catalogue of the user for a language.

    The issue uses the translation form (``SHARE_ISSUE_TEMPLATE``); the URL fills in its fields.
    The catalogue is left out if the URL would get longer than ``SHARE_URL_MAX_LENGTH``.

    Args:
        code: The language.
        catalogue: The catalogue of the user, as text.

    Returns:
        ``(url, includes_catalogue)``.
    """
    language = f"{Locale.parse(code).english_name or code} ({code})"
    params = {
        "template": SHARE_ISSUE_TEMPLATE,
        "title": f"[TRANSLATION]: {language}",
        "language": language,
        "kind": SHARE_ISSUE_KIND,
    }
    fenced = f"```po\n{catalogue}```"
    url = f"{SHARE_ISSUE_URL}?{urlencode({**params, 'catalogue': fenced})}"
    if len(url) <= SHARE_URL_MAX_LENGTH:
        return url, True
    return f"{SHARE_ISSUE_URL}?{urlencode(params)}", False


def ShareButton(code: str) -> Optional[Div]:
    """Link that shares the saved catalogue of the user as a GitHub issue, like a profile.

    Opens a new issue with the translation form in the browser, filled in with the catalogue;
    nothing is sent by AEOZdash. If the catalogue is too large for the URL, the hint asks to
    attach the downloaded file.

    Args:
        code: The language.

    Returns:
        The link with its hint; None if the user has no readable catalogue of the language.
    """
    try:
        catalogue = user_catalogue_path(code).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    url, includes_catalogue = share_issue_url(code, catalogue)
    if includes_catalogue:
        hint = tr("Opens a GitHub issue containing your saved translations.")
    else:
        hint = tr(
            "Your translations are too large to include automatically. Download the translation "
            "and attach the file to the GitHub issue."
        )
    link = ButtonLink(
        tr("Share"),
        href=url,
        target="_blank",
        rel="noopener noreferrer",
        title=hint,
        aria_label=tr("Share on GitHub. {hint}", hint=hint),
        cls=ButtonT.default,
    )
    if includes_catalogue:
        return Div(link, cls="flex items-center")
    return Div(link, P(hint, cls="text-sm"), cls="flex flex-wrap items-center gap-2")


def TranslationForm(
    code: Optional[str] = None,
    show_all: bool = False,
    entered: Optional[Catalog] = None,
    error: Optional[str] = None,
    notice: Optional[str] = None,
) -> Div:
    """The form translators translate in, with saving, sharing and the download of the result.

    Args:
        code: Language to translate into; the first one with a catalogue if None.
        show_all: Whether to show translated texts too, for corrections.
        entered: Texts entered and not saved yet, see ``entered_catalogue()``; None for none.
        error: Why the last request of the translator failed, None if it did not.
        notice: What the last request of the translator did, None for nothing to tell.

    Returns:
        The form, to be replaced by the answers to its controls.
    """
    coverage = [entry for entry in language_coverage() if entry.code != SOURCE_LANGUAGE]
    shipped = [entry.code for entry in coverage]
    if code is None:
        code = shipped[0] if shipped else "de"
    texts = form_texts(code, show_all=show_all, entered=entered)
    examples = _plural_examples(code)
    has_user_catalogue = any(entry.code == code and entry.changed for entry in coverage)
    content: list[Any] = [_controls(code, shipped, show_all)]
    if error:
        content.append(Error(error))
    if notice:
        content.append(Success(notice))
    content.append(
        P(
            tr(
                "Save keeps your texts in AEOZdash ({path}) and shows them at once. Share sends "
                "them to the AEOZ project on GitHub, so that AEOZ ships them for everyone. "
                'Tick "Needs a check" for a translation you are not sure about: AEOZdash does '
                "not show it.",
                path=str(user_catalogue_path(code)),
            ),
            cls="text-sm",
        )
    )
    actions: list[Any] = []
    hx = {
        "hx_post": request_url_for("/aeozdash/translations"),
        "hx_target": f"#{TRANSLATION_FORM_ID}",
        "hx_swap": "outerHTML",
        "hx_include": f"#{TRANSLATION_FORM_ID} [name=show_all]",
    }
    if texts:
        actions.append(
            Button(
                tr("Save"),
                type="button",
                hx_vals=action_vals("save"),
                cls=ButtonT.primary,
                **hx,
            )
        )
    actions.append(Button(tr("Download translation"), type="submit", cls=ButtonT.default))
    if has_user_catalogue:
        share = ShareButton(code)
        if share is not None:
            actions.append(share)
        actions.append(
            Button(
                tr("Delete your translations"),
                type="button",
                hx_vals=action_vals("delete"),
                hx_confirm=tr(
                    "Delete your translations into {language}? AEOZdash shows the packaged texts "
                    "again.",
                    language=language_name(code),
                ),
                cls=ButtonT.default,
                **hx,
            )
        )
    if not texts:
        content.append(P(tr("All texts are translated.")))
    content.append(
        Form(
            Div(
                Table(
                    Thead(
                        Tr(
                            Th(tr("English text")),
                            Th(tr("Translation")),
                            Th(tr("Needs a check")),
                            Th(tr("Used in")),
                        )
                    ),
                    Tbody(*(_text_row(text, examples) for text in texts)),
                    cls="text-xs",
                ),
                cls="overflow-x-auto",
            )
            if texts
            else "",
            Div(*actions, cls="flex flex-wrap items-center gap-3"),
            HiddenInput(name="entered_language", value=code),
            action=request_url_for(f"/aeozdash/translations/{code}.po"),
            method="post",
            id=TRANSLATION_TEXTS_ID,
            data_language=code,
            data_entered="true" if entered is not None else "false",
            cls="space-y-2",
        )
    )
    content.append(Script(TRANSLATION_FORM_SCRIPT))
    return Div(*content, id=TRANSLATION_FORM_ID, cls="space-y-3")


def AdminTranslations() -> tuple[str, list[Card]]:
    """Creates the translation cards of the category "AEOZdash configuration" of the Admin page.

    The translations of the user are kept by AEOZdash itself, like its settings.

    Returns:
        The category and its cards: the coverage and the translation form.
    """
    return AEOZDASH_CONFIGURATION_CATEGORY, [
        CoverageCard(language_coverage()),
        Card(
            Details(
                Summary(
                    DivHStacked(UkIcon(icon="list-todo"), P(tr("Translate"))),
                    cls="list-none",
                ),
                TranslationForm(),
            ),
        ),
    ]


def register_routes(app: FastHTML, services: PageServices) -> None:
    """Add the routes of the translation form of the Admin page to the AEOZdash application.

    Args:
        app: The AEOZdash application.
        services: What the routes of all pages share.
    """

    @app.get("/aeozdash/translations/{filename}")
    def get_aeozdash_translation_file(request: Request, filename: str) -> Response:
        """Download the translation template or the catalogue of a language.

        The catalogue of a language the user has translated holds the packaged texts with those of
        the user, as AEOZdash shows them; otherwise it is the packaged file.

        Args:
            request (Request): The incoming FastHTML request.
            filename (str): ``aeozdash.pot``, or ``<code>.po`` of a shipped language or one the user
                has a catalogue of.

        Returns:
            Response: The file as an attachment; 404 for any other name.
        """
        code = filename.removesuffix(".po")
        if code != filename and code in user_languages():
            return Response(
                build_catalogue(code, {}, set()),
                media_type=GETTEXT_MEDIA_TYPE,
                headers={"Content-Disposition": f'attachment; filename="{filename}"'},
            )
        path = catalogue_files().get(filename)
        if path is None:
            return JSONResponse({"error": "File not found"}, status_code=404)
        return FileResponse(path=path, filename=filename, media_type=GETTEXT_MEDIA_TYPE)

    async def post_aeozdash_translations(request: Request) -> HTMLResponse:
        """Answer the controls of the translation form of the Admin page.

        The form fields are ``action``, ``language``, ``show_all``, for ``import`` the file
        ``catalogue``, and the translations entered so far (see ``entered_texts()``) with
        ``entered_language``, the language they were entered for. The actions:

        - ``show`` (default) and ``new``: show the form for ``language``. Unsaved entered texts of
          that language are shown again, so switching "Show all texts" or a refused input loses no
          work.
        - ``save``: save the entered texts in the catalogue of the user (``entered_language``).
        - ``delete``: remove the catalogue of the user for ``entered_language``.
        - ``import``: save the texts of the uploaded catalogue in the catalogue of the user.

        The catalogues of the user live in the user data directory of AEOZdash; AEOZdash shows them
        at once.

        A plain Starlette route, like ``post_aeozdash_translation_file()``.

        Args:
            request (Request): The incoming request.

        Returns:
            HTMLResponse: The translation form for the chosen language or uploaded catalogue.
        """
        form = await request.form(max_fields=TRANSLATION_FORM_MAX_FIELDS)
        action = str(form.get("action", "show"))
        show_all = form.get("show_all") == "true"
        entered_language = str(form.get("entered_language", ""))
        values, needs_check = entered_texts(form.multi_items())
        try:
            entered_code = check_language(entered_language) if entered_language else None
        except TranslatorInputError:
            entered_code = None
        entered = entered_catalogue(entered_code, values, needs_check) if entered_code else None
        try:
            if action == "import":
                upload = form.get("catalogue")
                content = (
                    await upload.read(UPLOAD_MAX_BYTES + 1)
                    if isinstance(upload, UploadFile)
                    else b""
                )
                code, count = await asyncio.to_thread(import_user_catalogue, content)
                notice = trn(
                    "Imported: {n} text of yours is saved.",
                    "Imported: {n} texts of yours are saved.",
                    count,
                )
                component = TranslationForm(code, show_all=show_all, notice=notice)
            elif action == "save":
                code = check_language(entered_language)
                count = await asyncio.to_thread(save_user_catalogue, code, values, needs_check)
                notice = trn(
                    "Saved: AEOZdash shows your translations now ({n} text of yours).",
                    "Saved: AEOZdash shows your translations now ({n} texts of yours).",
                    count,
                )
                component = TranslationForm(code, show_all=show_all, notice=notice)
            elif action == "delete":
                code = check_language(entered_language)
                await asyncio.to_thread(delete_user_catalogue, code)
                component = TranslationForm(
                    code,
                    show_all=show_all,
                    notice=tr("Deleted: AEOZdash shows the packaged texts again."),
                )
            else:
                code = check_language(str(form.get("language", "")).strip())
                # Entered texts belong to their language; the page asks before switching
                unsaved = entered if code == entered_code else None
                component = TranslationForm(code, show_all=show_all, entered=unsaved)
        except TranslatorInputError as exc:
            component = TranslationForm(
                entered_code,
                show_all=show_all,
                entered=entered,
                error=tr(exc.template, **exc.values),
            )
        return HTMLResponse(to_xml(component))

    async def post_aeozdash_translation_file(request: Request) -> Response:
        """Download the catalogue of a language with the texts entered in the translation form.

        The path parameter ``filename`` is ``<code>.po`` of the language; the form fields are the
        entered translations, see ``entered_texts()``. The catalogue holds the packaged texts, those
        of the user and the entered ones; nothing is saved.

        A plain Starlette route: FastHTML parses forms with at most 1000 fields before the handler
        runs, and a form with all texts has more.

        Args:
            request (Request): The incoming request.

        Returns:
            Response: The catalogue as an attachment; 404 for a file name that names no language.
        """
        filename = str(request.path_params["filename"])
        code = filename.removesuffix(".po")
        try:
            if code == filename:
                raise ValueError(f"No catalogue file name: {filename}")
            check_language(code)
        except ValueError:
            return JSONResponse({"error": "File not found"}, status_code=404)
        form = await request.form(max_fields=TRANSLATION_FORM_MAX_FIELDS)
        values, needs_check = entered_texts(form.multi_items())
        return Response(
            build_catalogue(code, values, needs_check),
            media_type=GETTEXT_MEDIA_TYPE,
            headers={"Content-Disposition": f'attachment; filename="{code}.po"'},
        )

    app.add_route(Route("/aeozdash/translations", post_aeozdash_translations, methods=["POST"]))
    app.add_route(
        Route("/aeozdash/translations/{filename}", post_aeozdash_translation_file, methods=["POST"])
    )
