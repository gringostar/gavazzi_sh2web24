"""Discover controls from a Carlo Gavazzi SH2WEB24 controller."""

from __future__ import annotations

import logging
from collections import Counter

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.helpers import selector

from .areas import assign_unassigned_areas
from .client import ControllerClient, ControllerError
from .connections import parse_connections
from .const import (
    CONF_ENTITIES,
    CONF_POLL_INTERVAL,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_PORT,
    DEFAULT_TIMEOUT,
    DOMAIN,
)
from .discovery import (
    DriverAuthenticationError,
    DriverFetchError,
    async_fetch_driver,
    async_fetch_functions,
    async_probe_host_key,
)
from .mapping import Control, parse_driver, suggest_controller_name
from .observations import parse_observations

LOGGER = logging.getLogger(__name__)


class GavazziConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self):
        self._connection = {}
        self._credentials = {}
        self._controls: list[Control] = []
        self._host_key = None
        self._fingerprint = ""
        self._name = "SH2WEB24"
        self._entry = None
        self._observations = []
        self._connections = {}
        self._connections_status = "not_available"

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None and not user_input[CONF_HOST].strip():
            errors[CONF_HOST] = "invalid_host"
            user_input = None
        if user_input is not None:
            host = user_input[CONF_HOST].strip().lower()
            self._host_key = None
            self._fingerprint = ""
            self._connection = {
                CONF_HOST: host,
                CONF_PORT: user_input[CONF_PORT],
                CONF_POLL_INTERVAL: user_input[CONF_POLL_INTERVAL],
            }
            await self.async_set_unique_id(f"{host}:{user_input[CONF_PORT]}")
            self._abort_if_unique_id_configured()
            result = await self._async_start_discovery()
            if isinstance(result, str):
                errors["base"] = result
            else:
                return result
        defaults = user_input or {}
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, "")): str,
                    vol.Required(CONF_PORT, default=defaults.get(CONF_PORT, DEFAULT_PORT)): vol.All(
                        vol.Coerce(int), vol.Range(min=1, max=65535)
                    ),
                    vol.Required(
                        CONF_POLL_INTERVAL,
                        default=defaults.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL),
                    ): vol.All(vol.Coerce(int), vol.Range(min=2, max=300)),
                }
            ),
            errors=errors,
        )

    async def async_step_reconfigure(self, user_input=None):
        """Refresh module signals without removing existing controls or their IDs."""
        self._entry = self._get_reconfigure_entry()
        errors = {}
        if user_input is not None:
            self._connection = {
                key: self._entry.data[key] for key in (CONF_HOST, CONF_PORT, CONF_POLL_INTERVAL)
            }
            result = await self._async_start_discovery()
            if isinstance(result, str):
                errors["base"] = result
            else:
                return result
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema({}),
            errors=errors,
        )

    async def _async_start_discovery(self):
        try:
            self._host_key = await async_probe_host_key(self._connection[CONF_HOST])
            self._fingerprint = self._host_key.get_fingerprint("sha256")
            if self._entry and self._entry.data.get("ssh_fingerprint") not in (
                None,
                "",
                self._fingerprint,
            ):
                return "host_key_changed"
        except DriverFetchError:
            return "cannot_fetch"
        return await self.async_step_sftp()

    async def _async_fetch(self, credentials: dict[str, str]) -> str | None:
        """Fetch and parse configuration using the pinned controller identity."""
        try:
            text = await async_fetch_driver(
                self._connection[CONF_HOST],
                credentials[CONF_USERNAME],
                credentials[CONF_PASSWORD],
                self._host_key,
            )
            self._controls = await self.hass.async_add_executor_job(parse_driver, text)
            self._observations = await self.hass.async_add_executor_job(parse_observations, text)
            self._name = (
                self._entry.title
                if self._entry
                else await self.hass.async_add_executor_job(suggest_controller_name, text)
            )
        except DriverAuthenticationError:
            return "invalid_auth"
        except DriverFetchError:
            return "cannot_fetch"
        except (ValueError, RecursionError):
            return "invalid_mapping"
        self._connections = {}
        self._connections_status = "not_available"
        try:
            functions = await async_fetch_functions(
                self._connection[CONF_HOST],
                credentials[CONF_USERNAME],
                credentials[CONF_PASSWORD],
                self._host_key,
            )
            self._connections = await self.hass.async_add_executor_job(
                parse_connections,
                text,
                functions,
            )
            self._connections_status = "available"
        except (DriverFetchError, ValueError, RecursionError) as exc:
            LOGGER.warning(
                "Configured connections unavailable (%s); controls remain available",
                type(exc).__name__,
            )
        return None

    async def async_step_sftp(self, user_input=None, *, fetch_error=None):
        errors = {"base": fetch_error} if fetch_error else {}
        saved = self._entry.data if self._entry else {}
        saved_username = saved.get(CONF_USERNAME, "")
        saved_password = saved.get(CONF_PASSWORD, "")
        can_reuse = bool(saved_username and saved_password)
        if user_input is not None:
            username = user_input[CONF_USERNAME].strip()
            password = user_input.get(CONF_PASSWORD, "")
            if not password and username == saved_username:
                password = saved_password
            if not username or not password:
                errors["base"] = "invalid_auth"
            else:
                credentials = {CONF_USERNAME: username, CONF_PASSWORD: password}
                error = await self._async_fetch(credentials)
                if error is None:
                    self._credentials = credentials
                    return await self.async_step_select()
                errors["base"] = error
        return self.async_show_form(
            step_id="sftp",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_USERNAME,
                        default=(user_input or {}).get(CONF_USERNAME, saved_username),
                    ): str,
                    (vol.Optional if can_reuse else vol.Required)(
                        CONF_PASSWORD
                    ): selector.TextSelector(
                        selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                    ),
                }
            ),
            errors=errors,
        )

    async def async_step_select(self, user_input=None):
        """Let the user choose controls before validating their Modbus reads."""
        errors = {}
        choices = {control.unique_id: control for control in self._controls}
        counts = Counter(control.name for control in self._controls)
        labels = {}
        for control in self._controls:
            label = control.name
            if counts[control.name] > 1:
                location = (
                    " / ".join(control.room.split(" / ")[-2:])
                    if control.room
                    else str(control.address)
                )
                label += f" · {location}"
            labels[control.unique_id] = label
        if user_input is not None:
            selected = user_input[CONF_ENTITIES]
            self._name = user_input.get(CONF_NAME, "").strip()
            if not self._name:
                errors[CONF_NAME] = "invalid_name"
            elif (
                not selected
                or len(selected) != len(set(selected))
                or set(selected) - choices.keys()
            ):
                errors["base"] = "no_controls"
            else:
                controls = [choices[uid] for uid in selected]
                client = ControllerClient(
                    self._connection[CONF_HOST],
                    self._connection[CONF_PORT],
                    DEFAULT_TIMEOUT,
                    controls,
                )
                try:
                    await client.async_read_states()
                except ControllerError:
                    errors["base"] = "cannot_connect"
                finally:
                    client.close()
                if not errors:
                    data = {
                        **self._connection,
                        **self._credentials,
                        CONF_ENTITIES: [control.as_dict() for control in controls],
                        "observations": [point.as_dict() for point in self._observations],
                        "configured_connections": self._connections,
                        "connections_status": self._connections_status,
                        "discovery_source": "controller",
                        "ssh_fingerprint": self._fingerprint,
                    }
                    if self._entry:
                        assign_unassigned_areas(
                            self.hass, self._entry, self._observations, controls
                        )
                        return self.async_update_reload_and_abort(
                            self._entry,
                            title=self._name,
                            data_updates=data,
                        )
                    return self.async_create_entry(title=self._name, data=data)
        return self.async_show_form(
            step_id="select",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_NAME, default=self._name): str,
                    vol.Required(
                        CONF_ENTITIES,
                        default=(user_input or {}).get(
                            CONF_ENTITIES,
                            [
                                c["unique_id"]
                                for c in self._entry.data[CONF_ENTITIES]
                                if c["unique_id"] in choices
                            ]
                            if self._entry
                            else list(choices),
                        ),
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            multiple=True,
                            options=[
                                {
                                    "value": control.unique_id,
                                    "label": labels[control.unique_id],
                                }
                                for control in self._controls
                            ],
                        )
                    ),
                }
            ),
            errors=errors,
        )
