"""Reusable AEOZdash forms and prompt for PV module data."""

import json
from typing import Any
from urllib.parse import urlencode

from aeoz.applications.aeozdash.components.action import action_attrs
from aeoz.applications.aeozdash.components.html import (
    Button,
    ButtonT,
    Card,
    Code,
    Details,
    Form,
    FormLabel,
    HiddenInput,
    Pre,
    Summary,
    TextArea,
)
from aeoz.applications.aeozdash.translation import tr

PV_MODULE_AI_PROMPT = """Convert values from a manufacturer datasheet or copied Photovoltaikforum module-database entry into the AEOZ CEC input fields below. Return only one JSON object with these exact keys and units:
{
  "manufacturer": "",
  "model": "",
  "technology": "Mono-c-Si | Multi-c-Si | Poly-c-Si | CIS | CIGS | CdTe | Amorphous",
  "bifacial": false,
  "stc_w": null,
  "v_oc_ref": null,
  "i_sc_ref": null,
  "v_mp_ref": null,
  "i_mp_ref": null,
  "alpha_sc": null,
  "alpha_sc_unit": "A/C",
  "beta_oc": null,
  "beta_oc_unit": "V/C",
  "gamma_pmp": null,
  "t_noct": null,
  "n_s": null,
  "length_m": null,
  "width_m": null,
  "source_description": "Manufacturer datasheet",
  "source_url": "",
  "datasheet_revision": ""
}

For Photovoltaikforum values, map Hersteller to manufacturer, Typ to model, Leistung/Nennleistung to stc_w, Spannung (MPP) to v_mp_ref, and Strom (MPP) to i_mp_ref. Map Zelltyp only when it clearly matches one of the listed CEC technologies. Convert explicitly stated dimensions to metres. The forum's physical Anzahl Zellen is not n_s: leave n_s null unless the number of cells in series is explicitly provided. Wirkungsgrad is not a CEC input field and must not be used to invent any electrical value.

Use null for values the source does not state; never guess. Use alpha_sc in A/°C and beta_oc in V/°C. If the source gives either as %/°C, return that coefficient and set its matching unit field to "%/C". gamma_pmp is always %/°C. Dimensions are in metres, STC is in watts, and n_s is the number of cells in series. Set source_description to "Photovoltaikforum module database" when the values come from that database, and include the module record URL in source_url when available. Check Vmp <= Voc, Imp <= Isc, and STC agrees with Vmp × Imp within 3%. The technology must be one of the listed values. The forum overview alone does not provide Voc, Isc, temperature coefficients or cells in series; leave them null unless they are supplied by another source. Such an entry can calculate peak power but is not ready for PVLib."""

PV_MODULE_EXAMPLE = {
    "manufacturer": "Manufacturer",
    "model": "Model-430W",
    "technology": "Mono-c-Si",
    "bifacial": False,
    "stc_w": 430,
    "v_oc_ref": None,
    "i_sc_ref": None,
    "v_mp_ref": None,
    "i_mp_ref": None,
    "alpha_sc": None,
    "alpha_sc_unit": "A/C",
    "beta_oc": None,
    "beta_oc_unit": "V/C",
    "gamma_pmp": None,
    "t_noct": None,
    "n_s": None,
    "length_m": None,
    "width_m": None,
    "source_description": "Manufacturer datasheet",
    "source_url": "",
    "datasheet_revision": "",
}
PV_MODULE_ISSUE_URL = "https://github.com/b0661/AEOZ/issues/new"
PV_MODULE_ISSUE_TEMPLATE = "pv-module.yml"
PV_MODULE_SHARE_URL_MAX_LENGTH = 8000


def module_input_document(entry: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return editable input fields from an API entry or a new-entry example."""
    if entry is None:
        return dict(PV_MODULE_EXAMPLE)
    return {key: entry[key] for key in PV_MODULE_EXAMPLE if key in entry}


def pv_module_issue_url(entry: dict[str, Any]) -> tuple[str, bool]:
    """Return a prefilled issue URL and whether it contains the module document."""
    document = module_input_document(entry)
    title = f"[PV MODULE]: {document.get('manufacturer', '')} {document.get('model', '')}".strip()
    params = {"template": PV_MODULE_ISSUE_TEMPLATE, "title": title}
    for text in (
        json.dumps(document, indent=1, ensure_ascii=False),
        json.dumps(document, separators=(",", ":"), ensure_ascii=False),
    ):
        url = f"{PV_MODULE_ISSUE_URL}?{urlencode({**params, 'module': text})}"
        if len(url) <= PV_MODULE_SHARE_URL_MAX_LENGTH:
            return url, True
    return f"{PV_MODULE_ISSUE_URL}?{urlencode(params)}", False


def PVModuleDataForm(
    action: str,
    target: str,
    entry: dict[str, Any] | None = None,
    identifier: str | None = None,
    button_label: str | None = None,
    category: str | None = None,
) -> Card:
    """Render a JSON editor for manual or AI-pasted PV module data.

    Args:
        action: Wizard or Admin action that saves the document.
        target: URL receiving the form.
        entry: Existing entry to edit, or ``None`` for a new entry.
        identifier: CEC identifier of the existing entry.
        button_label: Optional label for the submit button.

    Returns:
        Card: A form with a copyable prompt and a structured JSON editor.
    """
    form_suffix = identifier or action
    prompt_id = f"pv-module-ai-prompt-{form_suffix}"
    input_id = f"pv-module-json-{form_suffix}"
    prompt = Details(
        Summary(tr("AI datasheet prompt")),
        Button(
            tr("Copy AI Prompt"),
            type="button",
            cls=ButtonT.secondary,
            onclick=(
                f"navigator.clipboard.writeText(document.getElementById('{prompt_id}').textContent)"
            ),
        ),
        Pre(Code(PV_MODULE_AI_PROMPT), id=prompt_id, cls="text-xs overflow-x-auto max-h-96"),
    )
    fields = [
        HiddenInput(name="action", value=action),
        HiddenInput(name="identifier", value=identifier or ""),
        HiddenInput(name="category", value=category) if category else None,
        FormLabel(tr("Module data (JSON)"), fr=input_id),
        TextArea(
            json.dumps(module_input_document(entry), ensure_ascii=False, indent=2),
            id=input_id,
            name="module_json",
            rows=18,
            required=True,
            cls="font-mono text-xs w-full",
        ),
        Button(
            button_label or (tr("Update module") if identifier else tr("Add module")),
            type="submit",
            cls=ButtonT.primary,
        ),
    ]
    if identifier:
        fields.append(HiddenInput(name="edit_identifier", value=identifier))
    return Card(
        prompt,
        Form(
            *fields,
            enctype="application/x-www-form-urlencoded",
            hx_swap="innerHTML",
            **action_attrs(target),
        ),
        cls="space-y-2",
    )
