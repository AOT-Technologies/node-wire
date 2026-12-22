# SPDX-FileCopyrightText: 2026 AOT Technologies
#
# SPDX-License-Identifier: Apache-2.0

"""connectors.yaml / config-document ``base_url`` overrides a RestConnector's baked default."""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar, Literal, Type

import pytest
from pydantic import BaseModel

from bindings.factory import ConnectorFactory
from node_wire_runtime import RestConnector, RestResponseOutput, nw_action
from node_wire_runtime.config_store import ConfigStoreError


class _ProbeInput(BaseModel):
    action: Literal["probe"] = "probe"


class _BaseUrlProbeConnector(RestConnector):
    connector_id = "base_url_probe"
    default_base_url = "https://baked.example.test"
    output_model: ClassVar[Type[BaseModel]] = RestResponseOutput
    _nw_abstract_base = False

    @nw_action("probe")
    async def probe(self, params: _ProbeInput, *, trace_id: str) -> RestResponseOutput:
        raise NotImplementedError


@pytest.fixture(autouse=True)
def _allow_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NW_MCP_SCOPE_POLICY_DEFAULT", "allow")
    monkeypatch.setenv(
        "NW_REST_ALLOWED_HOSTS", "override.example.test,top.example.test,nested.example.test"
    )


async def test_connectors_yaml_base_url_overrides_the_baked_default(tmp_path: Path) -> None:
    """Regression: the YAML bootstrap stores base_url under `config`, which was ignored."""
    config = tmp_path / "connectors.yaml"
    config.write_text(
        "connectors:\n"
        "  base_url_probe:\n"
        "    enabled: true\n"
        "    exposed_via: [mcp]\n"
        "    base_url: https://override.example.test\n",
        encoding="utf-8",
    )
    factory = ConnectorFactory(config)
    factory.load()

    connector = await factory.get("base_url_probe")

    assert isinstance(connector, RestConnector)
    assert connector.resolve_base_url() == "https://override.example.test"


async def test_top_level_base_url_wins_over_config_block(tmp_path: Path) -> None:
    config = tmp_path / "connectors.yaml"
    config.write_text("connectors: {}\n", encoding="utf-8")
    factory = ConnectorFactory(config)
    factory.load()
    factory.store.create(
        "acme",
        "base_url_probe",
        {
            "name": "default",
            "base_url": "https://top.example.test",
            "config": {"base_url": "https://nested.example.test"},
        },
    )

    connector = await factory.get("base_url_probe", tenant_id="acme")

    assert isinstance(connector, RestConnector)
    assert connector.resolve_base_url() == "https://top.example.test"


async def test_without_override_the_baked_default_is_used(tmp_path: Path) -> None:
    config = tmp_path / "connectors.yaml"
    config.write_text(
        "connectors:\n  base_url_probe:\n    enabled: true\n    exposed_via: [mcp]\n",
        encoding="utf-8",
    )
    factory = ConnectorFactory(config)
    factory.load()

    connector = await factory.get("base_url_probe")

    assert isinstance(connector, RestConnector)
    assert connector.resolve_base_url() == "https://baked.example.test"


def test_yaml_base_url_off_the_allowlist_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An override host must be in NW_REST_ALLOWED_HOSTS, YAML included."""
    monkeypatch.delenv("NW_REST_ALLOWED_HOSTS")
    config = tmp_path / "connectors.yaml"
    config.write_text(
        "connectors:\n"
        "  base_url_probe:\n"
        "    enabled: true\n"
        "    exposed_via: [mcp]\n"
        "    base_url: https://override.example.test\n",
        encoding="utf-8",
    )

    with pytest.raises(ConfigStoreError, match="base_url host is not allowed"):
        ConnectorFactory(config).load()


def _write_placeholder_config(tmp_path: Path) -> Path:
    config = tmp_path / "connectors.yaml"
    config.write_text(
        "connectors:\n"
        "  base_url_probe:\n"
        "    enabled: true\n"
        "    exposed_via: [rest]\n"
        "    base_url: ${NW_TEST_PROBE_BASE_URL}\n",
        encoding="utf-8",
    )
    return config


def test_unset_required_env_var_skips_the_default_config_instead_of_failing_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Regression: an unset ``${VAR}`` base_url reached the allowlist check and broke every host."""
    monkeypatch.delenv("NW_TEST_PROBE_BASE_URL", raising=False)
    factory = ConnectorFactory(_write_placeholder_config(tmp_path))

    with caplog.at_level("WARNING", logger="bindings.factory"):
        factory.load()

    assert factory.store.get("__default__", "base_url_probe", "default") is None
    assert factory.list_for_protocol("rest") == []
    assert factory.enabled_ids("rest") == ["base_url_probe"]
    warning = next(r for r in caplog.records if "not bootstrapped" in r.getMessage())
    assert getattr(warning, "missing_env_vars") == ["NW_TEST_PROBE_BASE_URL"]


async def test_set_env_var_bootstraps_the_default_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NW_TEST_PROBE_BASE_URL", "https://override.example.test")
    factory = ConnectorFactory(_write_placeholder_config(tmp_path))
    factory.load()

    connector = await factory.get("base_url_probe")

    assert isinstance(connector, RestConnector)
    assert connector.resolve_base_url() == "https://override.example.test"


def test_set_env_var_with_a_disallowed_host_still_fails_loudly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NW_TEST_PROBE_BASE_URL", "https://evil.example.test")
    factory = ConnectorFactory(_write_placeholder_config(tmp_path))

    with pytest.raises(ConfigStoreError):
        factory.load()


def test_playground_lists_an_unconfigured_connector_with_an_empty_base_url_field(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The playground offers to set up a connector whose ``${VAR}`` base_url is unset."""
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from playground.api.catalog import Catalog

    monkeypatch.delenv("NW_TEST_PROBE_BASE_URL", raising=False)
    factory = ConnectorFactory(_write_placeholder_config(tmp_path))
    factory.load()
    catalog = Catalog(lambda: factory, lambda: None)

    assert "base_url_probe" in catalog.connector_ids()
    fields = catalog.config_fields("base_url_probe")
    base_url = next(s for s in fields["settings"] if s["key"] == "base_url")
    assert base_url["default"] is None


@pytest.mark.parametrize(
    ("connector", "key"),
    [
        ("fhir_cerner", "CERNER_FHIR_BASE_URL"),
        ("fhir_epic", "EPIC_FHIR_BASE_URL"),
        ("salesforce", "SALESFORCE_INSTANCE_URL"),
    ],
)
def test_playground_form_lists_the_endpoint_first(connector: str, key: str) -> None:
    """The endpoint is the first secret field, in the same uppercase style as the others."""
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from playground.api.catalog import Catalog

    factory = ConnectorFactory(Path(__file__).parent / "fixtures" / "connectors_for_tests.yaml")
    factory.load()
    secrets = Catalog(lambda: factory, lambda: None).config_fields(connector)["secrets"]

    assert [s["key"] for s in secrets][0] == key
    assert secrets[0]["required"] is True
