"""Rights policy: deny by default, host allowlists, explicit overrides."""

import pytest

from wpxr.models import Rights, RightsStatus
from wpxr.registry import PolicyError


def test_statutes_allow_external_api(registry):
    rights = registry.rights("gesetze-im-internet")
    assert rights.rights_status == RightsStatus.OFFICIAL_WORK
    assert rights.redistribution_allowed is True
    assert rights.external_api_allowed is True


def test_wpk_exams_deny_external_api(registry):
    rights = registry.rights("wpk-exams")
    assert rights.rights_status == RightsStatus.UNKNOWN
    assert rights.redistribution_allowed is False
    assert rights.external_api_allowed is False
    assert registry.is_external_api_allowed(rights) is False


def test_user_import_denied_by_default(registry):
    rights = registry.rights("user-import", "byod-user")
    assert rights.external_api_allowed is False
    assert registry.is_external_api_allowed(rights) is False


def test_unknown_license_falls_back_to_unknown(registry):
    rights = registry.rights("gesetze-im-internet", "does-not-exist")
    assert rights.rights_status == RightsStatus.UNKNOWN
    assert rights.external_api_allowed is False


def test_source_cannot_be_more_permissive_than_license(registry):
    # IDW is copyrighted and its source policy denies transfer; an official-work
    # license override must not bypass that ceiling.
    rights = registry.rights("idw", "official-work-de")
    assert rights.external_api_allowed is False
    assert rights.redistribution_allowed is False

    # Verified official sources may allow it.
    assert registry.rights("bmf").external_api_allowed is True


def test_host_allowlist_enforced(registry):
    registry.check_host("https://www.gesetze-im-internet.de/hgb/xml.zip", "gesetze-im-internet")
    with pytest.raises(PolicyError):
        registry.check_host("https://example.com/hgb.xml", "gesetze-im-internet")
    with pytest.raises(PolicyError):
        registry.check_host("https://www.wpk.de/", "user-import")


def test_private_mode_blocks_even_open_licenses(settings, registry):
    settings.private_mode = True
    rights = registry.rights("gesetze-im-internet")
    assert registry.is_external_api_allowed(rights) is False


def test_allow_external_api_by_default_only_affects_unknown(registry, settings):
    rights = Rights(license="unknown", rights_status=RightsStatus.UNKNOWN)
    assert registry.is_external_api_allowed(rights) is False
    settings.allow_external_api_by_default = True
    assert registry.is_external_api_allowed(rights) is True
    # explicit per-document decision wins even then
    assert registry.is_external_api_allowed(rights, per_document_override=False) is False


def test_registry_validation_no_unknown_rights_redistributed(registry):
    for source in registry.sources.values():
        if source.rights_status == RightsStatus.UNKNOWN:
            assert source.redistribution_allowed is False, source.id
            assert source.external_api_allowed is False, source.id


def test_all_verified_sources_have_endpoints_and_dates(registry):
    for source in registry.sources.values():
        if source.status == "verified" and source.id != "user-import":
            assert source.verified_at, source.id
            assert source.endpoints or source.id == "user-import", source.id


def test_law_slugs_registered(registry):
    laws = {law["abbr"]: law for law in registry.laws}
    for abbr in ("HGB", "BGB", "EStG", "UStG", "WPO", "WiPrPruefV"):
        assert abbr in laws, abbr
        assert laws[abbr]["slug"], abbr


def test_settings_accept_blank_optional_pricing(monkeypatch, tmp_path):
    """.env often has `LLM_INPUT_COST_PER_1M=` (blank) -> must mean None, not crash."""
    from wpxr.config import Settings

    monkeypatch.setenv("LLM_INPUT_COST_PER_1M", "")
    monkeypatch.setenv("LLM_OUTPUT_COST_PER_1M", "")
    settings = Settings(_env_file=None, data_dir=tmp_path / "d", sources_dir=tmp_path / "s")
    assert settings.llm_input_cost_per_1m is None
    assert settings.llm_output_cost_per_1m is None
