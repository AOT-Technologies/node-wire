# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Display names, descriptions, categories and monograms for the Connectors screen.

Connectors carry no display metadata, so the playground keeps it for the hand-written ones;
generated connectors fall back to a humanised id, their README's first line and "Generated".
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

_META: dict[str, dict[str, str]] = {
    "fhir_epic": {
        "name": "Epic FHIR",
        "category": "Healthcare",
        "monogram": "E",
        "description": "Patients, encounters and clinical documents over SMART on FHIR.",
    },
    "fhir_cerner": {
        "name": "Cerner FHIR",
        "category": "Healthcare",
        "monogram": "C",
        "description": "Oracle Health (Cerner) patients, encounters and documents.",
    },
    "slack": {
        "name": "Slack",
        "category": "Messaging",
        "monogram": "Sl",
        "description": "Post messages, direct messages and files to Slack.",
    },
    "smtp": {
        "name": "SMTP",
        "category": "Messaging",
        "monogram": "SM",
        "description": "Send email through your SMTP relay.",
    },
    "stripe": {
        "name": "Stripe",
        "category": "Payments",
        "monogram": "St",
        "description": "Customers, charges, invoices and subscriptions.",
    },
    "salesforce": {
        "name": "Salesforce",
        "category": "CRM",
        "monogram": "Sf",
        "description": "Records, leads, contacts and SOQL queries.",
    },
    "google_drive": {
        "name": "Google Drive",
        "category": "Files",
        "monogram": "GD",
        "description": "Files, folders, permissions and shared drives.",
    },
    "http_generic": {
        "name": "HTTP",
        "category": "Developer",
        "monogram": "H",
        "description": "Call any HTTPS endpoint (behind the SSRF guard).",
    },
    "postgres": {
        "name": "PostgreSQL",
        "category": "Databases",
        "monogram": "PG",
        "description": "Query, inspect and manage a PostgreSQL database.",
    },
    "n8n": {
        "name": "n8n",
        "category": "Automation",
        "monogram": "n8",
        "description": "Workflows, executions and credentials of an n8n instance.",
    },
    "github": {
        "name": "GitHub",
        "category": "Developer",
        "monogram": "GH",
        "description": "Repositories, issues, pull requests and actions.",
    },
    "experian_businesses": {
        "name": "Experian Business",
        "category": "Credit",
        "monogram": "Ex",
        "description": "Business credit reports, scores, bankruptcies and liens (billed per report).",
    },
    "fineract": {
        "name": "Apache Fineract",
        "category": "Lending",
        "monogram": "Fi",
        "description": "Core banking: clients, loans, savings, repayments and accounting.",
    },
    "opensanctions": {
        "name": "OpenSanctions",
        "category": "Compliance",
        "monogram": "OS",
        "description": "Screen people and companies against sanctions, PEP and watch lists.",
    },
}


def humanise(identifier: str) -> str:
    words = re.sub(r"[_\-]+", " ", identifier).strip()
    return words[:1].upper() + words[1:] if words else identifier


def monogram_for(name: str) -> str:
    parts = [p for p in re.split(r"[\s_\-]+", name) if p]
    if len(parts) >= 2:
        return (parts[0][0] + parts[1][0]).upper()
    return (parts[0][:2] if parts else "?").capitalize()


def readme_path(connector_cls: Any) -> Path | None:
    module = __import__(connector_cls.__module__.rsplit(".", 1)[0], fromlist=["__file__"])
    file = getattr(module, "__file__", None)
    if not file:
        return None
    path = Path(file).parent / "README.md"
    return path if path.is_file() else None


def _readme_summary(path: Path | None) -> str:
    if path is None:
        return ""
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s or s.startswith(("#", ">", "|", "<!--", "SPDX", "-")):
            continue
        return s[:160]
    return ""


def display(connector_id: str, connector_cls: Any) -> dict[str, str]:
    meta = dict(_META.get(connector_id, {}))
    generated = any(m.http_method for m in connector_cls.sdk_action_metas().values())
    name = meta.get("name") or humanise(connector_id)
    return {
        "name": name,
        "description": meta.get("description")
        or _readme_summary(readme_path(connector_cls))
        or "Generated from an OpenAPI document.",
        "category": meta.get("category") or ("Generated" if generated else "Other"),
        "monogram": meta.get("monogram") or monogram_for(name),
    }
