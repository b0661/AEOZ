"""Validate module data submitted through the PV module GitHub issue form."""

import json
import re
import sys
from pathlib import Path
from typing import Any

from aeoz.core.pydantic import ValidationError
from aeoz.prediction.pvmodule import PVModuleInput, pv_module_entry

MODULE_FIELD_HEADING = "### Module data (JSON)"
_JSON_FENCE = re.compile(r"\A```(?:json)?\s*\n(.*?)\n```\s*\Z", re.DOTALL | re.IGNORECASE)


def module_document_from_issue(body: str) -> dict[str, Any]:
    """Extract the JSON module object from a GitHub issue form body."""
    heading_index = body.find(MODULE_FIELD_HEADING)
    if heading_index < 0:
        raise ValueError(f"Issue form field '{MODULE_FIELD_HEADING}' is missing.")
    content = body[heading_index + len(MODULE_FIELD_HEADING) :]
    next_heading = re.search(r"(?m)^### ", content)
    if next_heading is not None:
        content = content[: next_heading.start()]
    content = content.strip()
    fenced = _JSON_FENCE.fullmatch(content)
    if fenced is not None:
        content = fenced.group(1)
    value = json.loads(content)
    if not isinstance(value, dict):
        raise ValueError("The module field must contain one JSON object.")
    return value


def validate_pv_module_issue_body(body: str) -> tuple[bool, str]:
    """Validate schema, physical relationships and CEC parameter fitting for one issue body."""
    try:
        module = PVModuleInput.model_validate(module_document_from_issue(body))
    except ValidationError as exc:
        errors = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors(include_input=False)
        )
        return False, f"Module JSON validation failed: {errors}"
    except (ValueError, json.JSONDecodeError) as exc:
        return False, f"Module JSON validation failed: {exc}"
    entry = pv_module_entry(module)
    if not entry.pvlib_ready:
        return False, entry.fit_error or "CEC parameter fitting did not produce a usable model."
    return True, f"Validated `{entry.identifier}` and derived its CEC model parameters."


def main() -> int:
    """Print issue validation feedback and return a failing status for invalid submissions."""
    if len(sys.argv) != 2:
        print("Usage: validate_pv_module_issue.py <github-event.json>")
        return 2
    event_path = Path(sys.argv[1])
    try:
        event = json.loads(event_path.read_text(encoding="utf-8"))
        issue = event["issue"]
        body = issue["body"]
        title = issue["title"]
        if not isinstance(body, str) or not isinstance(title, str):
            raise ValueError("GitHub issue title or body is missing.")
    except (OSError, KeyError, TypeError, json.JSONDecodeError, ValueError) as exc:
        print(f"PV module issue validation could not read the event: {exc}")
        return 1
    if not title.startswith("[PV MODULE]:"):
        print("This issue is not a PV module submission.")
        return 2
    valid, message = validate_pv_module_issue_body(body)
    print(("✅ " if valid else "❌ ") + message)
    return 0 if valid else 1


if __name__ == "__main__":
    raise SystemExit(main())
