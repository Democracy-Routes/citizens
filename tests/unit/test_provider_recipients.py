# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
from citizens.services import provider_config
from citizens.services.consent_notice import render_notice


class MemoryStore:
    def __init__(self, values):
        self.values = values

    def get_value(self, key):
        return self.values.get(key)

    def set_value(self, key, value, sensitive=False):
        self.values[key] = value

    def delete_value(self, key):
        self.values.pop(key, None)


def test_facilitator_never_inherits_an_analysis_key_for_another_origin():
    store = MemoryStore({
        "analysis_api_key": "analysis-secret", "analysis_base_url": "https://analysis.example/v1",
        "analysis_model": "analysis-model", "facilitator_base_url": "https://other.example/v1",
        "facilitator_model": "facilitator-model",
    })
    base, key, model = provider_config.facilitator_model_config(store)
    assert base == "https://other.example/v1" and key == "" and model == "facilitator-model"
    assert provider_config._read_facilitator(store)["configured"] is False

    store.set_value("facilitator_api_key", "facilitator-secret")
    assert provider_config.facilitator_model_config(store)[1] == "facilitator-secret"
    store.delete_value("facilitator_api_key")
    store.set_value("facilitator_base_url", "https://analysis.example/facilitator")
    assert provider_config.facilitator_model_config(store)[1] == "analysis-secret"


def test_notice_discloses_the_facilitator_recipient_and_its_payload():
    store = MemoryStore({
        "stt_provider": "vosk", "vosk_url": "ws://localhost:2700", "analysis_enabled": "0",
        "facilitator_level": "active", "facilitator_api_key": "facilitator-secret",
        "facilitator_base_url": "https://facilitator.example/v1",
    })
    handling = provider_config._read_data_handling(store)
    notice = render_notice("en", handling)
    assert handling["facilitator_enabled"] is True and handling["facilitator_hosted"] is True
    assert "facilitator.example" in notice.text
    assert "Recent captions" in notice.text
    assert "previous facilitation notes" in notice.text


def test_local_facilitator_is_not_listed_as_an_external_recipient():
    store = MemoryStore({
        "stt_provider": "vosk", "vosk_url": "ws://localhost:2700", "analysis_enabled": "0",
        "facilitator_level": "active", "facilitator_api_key": "local-secret",
        "facilitator_base_url": "http://facilitator.internal/v1",
    })
    notice = render_notice("en", provider_config._read_data_handling(store))
    assert "facilitator.internal" not in notice.text
    assert "own server" in notice.text
