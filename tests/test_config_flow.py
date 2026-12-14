"""Tests for the OAuth2 config flow."""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import config_entry_oauth2_flow
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from custom_components.gecko.const import (
    API_BASE_URL,
    AUTH0_URL_BASE,
    DOMAIN,
    OAUTH2_AUTHORIZE,
    OAUTH2_CLIENT_ID,
    OAUTH2_TOKEN,
)

from .conftest import VESSEL

REDIRECT_URI = "https://example.com/auth/external/callback"

TOKEN = {
    "refresh_token": "new-refresh",
    "access_token": "new-access",
    "type": "Bearer",
    "expires_in": 3600,
}


@pytest.fixture(autouse=True)
async def setup_http(hass: HomeAssistant) -> None:
    """Serve the OAuth callback view, which the auth component registers."""
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "auth", {})


@pytest.fixture
def mock_gecko_api(aioclient_mock: AiohttpClientMocker) -> AiohttpClientMocker:
    aioclient_mock.post(OAUTH2_TOKEN, json=TOKEN)
    aioclient_mock.get(f"{AUTH0_URL_BASE}/userinfo", json={"sub": "auth0|user"})
    aioclient_mock.get(
        f"{API_BASE_URL}/v2/user/auth0|user",
        json={"account": {"accountId": 7, "name": "Home"}},
    )
    aioclient_mock.get(
        f"{API_BASE_URL}/v4/accounts/7/vessels", json={"vessels": [VESSEL]}
    )
    return aioclient_mock


async def _start_and_complete_oauth(
    hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator, flow: dict
) -> dict:
    state = config_entry_oauth2_flow._encode_jwt(
        hass, {"flow_id": flow["flow_id"], "redirect_uri": REDIRECT_URI}
    )
    assert flow["type"] is FlowResultType.EXTERNAL_STEP
    assert flow["url"].startswith(f"{OAUTH2_AUTHORIZE}?response_type=code&client_id={OAUTH2_CLIENT_ID}")
    assert "code_challenge=" in flow["url"]
    assert "offline_access" in flow["url"]

    client = await hass_client_no_auth()
    resp = await client.get(f"/auth/external/callback?code=abcd&state={state}")
    assert resp.status == 200
    return await hass.config_entries.flow.async_configure(flow["flow_id"])


@pytest.mark.usefixtures("current_request_with_host")
async def test_full_user_flow(
    hass: HomeAssistant,
    hass_client_no_auth: ClientSessionGenerator,
    mock_gecko_api: AiohttpClientMocker,
) -> None:
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await _start_and_complete_oauth(hass, hass_client_no_auth, flow)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Gecko - Home (1 vessels)"
    data = result["data"]
    assert data["account_id"] == "7"
    assert data["user_id"] == "auth0|user"
    assert data["token"]["refresh_token"] == "new-refresh"
    assert [v["vesselId"] for v in data["vessels"]] == [42]


@pytest.mark.usefixtures("current_request_with_host")
async def test_user_flow_aborts_when_account_lookup_fails(
    hass: HomeAssistant,
    hass_client_no_auth: ClientSessionGenerator,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    aioclient_mock.post(OAUTH2_TOKEN, json=TOKEN)
    aioclient_mock.get(f"{AUTH0_URL_BASE}/userinfo", status=500)

    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await _start_and_complete_oauth(hass, hass_client_no_auth, flow)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "api_error"


@pytest.mark.usefixtures("current_request_with_host")
async def test_reauth_updates_token_and_keeps_vessels(
    hass: HomeAssistant,
    hass_client_no_auth: ClientSessionGenerator,
    mock_config_entry: MockConfigEntry,
    mock_gecko_api: AiohttpClientMocker,
    mock_livestream: AsyncMock,
    mock_monitor_connection: AsyncMock,
) -> None:
    mock_config_entry.add_to_hass(hass)

    flow = await mock_config_entry.start_reauth_flow(hass)
    assert flow["type"] is FlowResultType.FORM
    assert flow["step_id"] == "reauth_confirm"

    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
    result = await _start_and_complete_oauth(hass, hass_client_no_auth, flow)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_config_entry.data["token"]["refresh_token"] == "new-refresh"
    assert mock_config_entry.data["vessels"] == [VESSEL]
