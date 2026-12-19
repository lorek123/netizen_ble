"""Config flow for Pet Netizen BLE."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
    async_last_service_info,
)
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import callback
from homeassistant.helpers import selector
from petnetizen_feeder import detect_device_type

from .connection import create_device
from .const import (
    CONF_DEVICE_TYPE,
    CONF_KEEP_CONNECTED,
    CONF_POLL_INTERVAL,
    CONF_VERIFICATION_CODE,
    DEFAULT_KEEP_CONNECTED,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_VERIFICATION_CODE,
    DOMAIN,
    MAX_POLL_INTERVAL,
    MIN_POLL_INTERVAL,
    SUPPORTED_BLE_NAME_PREFIXES,
    UNSUPPORTED_DEVICE_TYPES,
)

VERIFICATION_CODE_FIELD = {
    vol.Optional(CONF_VERIFICATION_CODE, default=DEFAULT_VERIFICATION_CODE): str
}


def _is_netizen_device(info: BluetoothServiceInfoBleak) -> bool:
    """True if the advertised name starts with a Pet Netizen prefix."""
    name = (info.name or "").strip().upper()
    return any(name.startswith(prefix) for prefix in SUPPORTED_BLE_NAME_PREFIXES)


def _title(info: BluetoothServiceInfoBleak) -> str:
    """'Du-W11B (A3D3)' from 'Du-W11B_E6C00709A3D3' at E6:C0:07:09:A3:D3."""
    model = (info.name or "").split("_", 1)[0].strip()
    suffix = info.address.replace(":", "")[-4:].upper()
    return f"{model} ({suffix})" if model else info.address


class NetizenBLEConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a Pet Netizen BLE config flow."""

    VERSION = 1

    def __init__(self) -> None:
        super().__init__()
        self._discovery: BluetoothServiceInfoBleak | None = None
        self._discovered: dict[str, BluetoothServiceInfoBleak] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> NetizenBLEOptionsFlow:
        return NetizenBLEOptionsFlow()

    async def _async_try_connect(self, address: str, name: str | None, code: str) -> str | None:
        """Connect once with the given code; return an error key, or None if it worked."""
        device = create_device(
            self.hass,
            address,
            name=name or address,
            verification_code=code or DEFAULT_VERIFICATION_CODE,
            device_type=detect_device_type(name),
            ble_name=name,
        )
        try:
            if await device.connect():
                return None
            return "invalid_verification_code" if device.verification_rejected else "cannot_connect"
        finally:
            await device.disconnect()

    def _entry_data(self, info: BluetoothServiceInfoBleak, code: str) -> dict[str, Any]:
        data: dict[str, Any] = {
            CONF_ADDRESS: info.address,
            CONF_DEVICE_TYPE: detect_device_type(info.name),
        }
        if code and code != DEFAULT_VERIFICATION_CODE:
            data[CONF_VERIFICATION_CODE] = code
        return data

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle a device found by Home Assistant's Bluetooth discovery."""
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        if not _is_netizen_device(discovery_info):
            return self.async_abort(reason="not_supported")
        if detect_device_type(discovery_info.name) in UNSUPPORTED_DEVICE_TYPES:
            return self.async_abort(
                reason="unsupported_model",
                description_placeholders={"name": discovery_info.name or ""},
            )
        self._discovery = discovery_info
        self.context["title_placeholders"] = {"name": _title(discovery_info)}
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm a discovered device."""
        assert self._discovery is not None
        errors: dict[str, str] = {}
        if user_input is not None:
            code = user_input.get(CONF_VERIFICATION_CODE, "").strip()
            info = self._discovery
            if not (error := await self._async_try_connect(info.address, info.name, code)):
                return self.async_create_entry(
                    title=_title(info), data=self._entry_data(info, code)
                )
            errors["base"] = error
        return self.async_show_form(
            step_id="bluetooth_confirm",
            data_schema=vol.Schema(VERIFICATION_CODE_FIELD),
            description_placeholders={"name": _title(self._discovery)},
            errors=errors,
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick a device Home Assistant's Bluetooth has seen but that is not set up yet."""
        errors: dict[str, str] = {}
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            await self.async_set_unique_id(address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            info = self._discovered[address]
            code = user_input.get(CONF_VERIFICATION_CODE, "").strip()
            if not (error := await self._async_try_connect(info.address, info.name, code)):
                return self.async_create_entry(
                    title=_title(info), data=self._entry_data(info, code)
                )
            errors["base"] = error
        else:
            configured = self._async_current_ids(include_ignore=False)
            for info in async_discovered_service_info(self.hass, connectable=True):
                if (
                    info.address not in configured
                    and _is_netizen_device(info)
                    and detect_device_type(info.name) not in UNSUPPORTED_DEVICE_TYPES
                ):
                    self._discovered[info.address] = info
            if not self._discovered:
                return self.async_abort(reason="no_devices_found")

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS): vol.In(
                        {
                            address: f"{_title(info)} – {address}"
                            for address, info in self._discovered.items()
                        }
                    ),
                    **VERIFICATION_CODE_FIELD,
                }
            ),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """The feeder rejected the stored verification code."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._async_step_code("reauth_confirm", self._get_reauth_entry(), user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the verification code."""
        return await self._async_step_code("reconfigure", self._get_reconfigure_entry(), user_input)

    async def _async_step_code(
        self,
        step_id: str,
        entry: ConfigEntry,
        user_input: dict[str, Any] | None,
    ) -> ConfigFlowResult:
        """Ask for a verification code and check it against the feeder."""
        errors: dict[str, str] = {}
        address = entry.data[CONF_ADDRESS]
        if user_input is not None:
            code = user_input.get(CONF_VERIFICATION_CODE, "").strip()
            info = async_last_service_info(self.hass, address, connectable=True)
            name = info.name if info else entry.title
            # The running entry holds the feeder's only connection; release it first.
            if entry.state is ConfigEntryState.LOADED:
                await entry.runtime_data.device.disconnect()
            if not (error := await self._async_try_connect(address, name, code)):
                data = {**entry.data}
                data.pop(CONF_VERIFICATION_CODE, None)
                if code and code != DEFAULT_VERIFICATION_CODE:
                    data[CONF_VERIFICATION_CODE] = code
                return self.async_update_reload_and_abort(entry, data=data)
            errors["base"] = error
        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_VERIFICATION_CODE,
                        default=entry.data.get(CONF_VERIFICATION_CODE, DEFAULT_VERIFICATION_CODE),
                    ): str
                }
            ),
            description_placeholders={"name": entry.title},
            errors=errors,
        )


class NetizenBLEOptionsFlow(OptionsFlowWithReload):
    """Connection options."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        options = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_KEEP_CONNECTED,
                        default=options.get(CONF_KEEP_CONNECTED, DEFAULT_KEEP_CONNECTED),
                    ): selector.BooleanSelector(),
                    vol.Required(
                        CONF_POLL_INTERVAL,
                        default=options.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL),
                    ): vol.All(
                        selector.NumberSelector(
                            selector.NumberSelectorConfig(
                                min=MIN_POLL_INTERVAL,
                                max=MAX_POLL_INTERVAL,
                                step=10,
                                unit_of_measurement="s",
                                mode=selector.NumberSelectorMode.BOX,
                            )
                        ),
                        vol.Coerce(int),
                    ),
                }
            ),
        )
