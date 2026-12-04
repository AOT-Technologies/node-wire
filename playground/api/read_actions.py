# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Read-only actions and safe live probes for the hand-written connectors.

Generated connectors need no entry: their actions carry an HTTP verb, and ``GET``/``HEAD`` mean
read-only. Used by Test connection (and the basis for write approvals in Chat if they return).
A test checks every name listed here exists on its connector.
"""

from __future__ import annotations

from typing import Any, Mapping

#: connector id → action names that only read.
READ_ACTIONS: Mapping[str, frozenset[str]] = {
    "fhir_epic": frozenset(
        {"read_patient", "search_patients", "search_encounter", "search_document_reference"}
    ),
    "fhir_cerner": frozenset(
        {"read_patient", "search_patients", "search_encounter", "search_document_reference"}
    ),
    "google_drive": frozenset(
        {"drive_about_get", "drive_files_list", "drive_files_get", "drive_drives_list"}
    ),
    "smtp": frozenset(
        {"ping", "check_connection", "get_server_capabilities", "get_tls_info", "get_help"}
    ),
    "postgres": frozenset({"ping", "list_schemas", "list_tables", "describe_table"}),
    "stripe": frozenset({"get_balance"}),
    "salesforce": frozenset({"describe_global"}),
    "slack": frozenset(),
    "http_generic": frozenset(),
}

#: connector id → (action, input) for Test connection's live, read-only probe. Absent → no safe
#: probe ("configuration valid · no live call").
PROBES: Mapping[str, tuple[str, Mapping[str, Any]]] = {
    "fhir_epic": ("search_patients", {"family_name": "nodewireprobe"}),
    "fhir_cerner": ("search_patients", {"family_name": "nodewireprobe"}),
    "google_drive": ("drive_files_list", {"pagesize": 1}),
    "smtp": ("check_connection", {}),
    "postgres": ("ping", {}),
    "stripe": ("get_balance", {}),
    "slack_api": ("auth_test", {}),
    "salesforce": ("describe_global", {}),
    "opensanctions": (
        "search_search_dataset_get",
        {"dataset": "default", "q": "nodewireprobe", "limit": 1},
    ),
    "fineract": ("retrieve_currencies", {}),
    # plaid: nearly every action is a POST, so the generated-connector pick lands on an FDX GET.
    # This reads the public sandbox bank (needs no customer token) and checks the key headers.
    "plaid": ("institutions_get_by_id", {"institution_id": "ins_109508", "country_codes": ["US"]}),
    # companies_house: the generated-connector pick lands on advanced-search, which the sandbox
    # host does not serve (404). Plain company search works on both sandbox and live.
    "companies_house": ("get_search_companies", {"q": "nodewireprobe"}),
    # n8n: the first GET alphabetically is a policy endpoint that needs an Enterprise license
    # (403 on Community). Listing one workflow works on every edition and checks the API key.
    "n8n": ("list_workflows", {"limit": 1}),
    # experian_businesses: deliberately no probe — every action is a billed credit-report POST.
}

_READ_VERBS = frozenset({"GET", "HEAD"})


def is_read_only(connector_id: str, action: str, http_method: str | None) -> bool:
    listed = READ_ACTIONS.get(connector_id)
    if listed is not None:
        return action in listed
    return (http_method or "").upper() in _READ_VERBS
