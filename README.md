# Carlo Gavazzi SH2WEB24

Home Assistant integration for the Carlo Gavazzi SH2WEB24 Smart House controller.
Requires Home Assistant **2026.11.0** or newer.

## Installation

1. [Open in Marketplace or HACS](https://my.home-assistant.io/redirect/hacs_repository/?owner=gringostar&repository=gavazzi_sh2web24&category=integration)
   and install **Carlo Gavazzi SH2WEB24**. Restart HA if prompted.
2. Go to **Settings → Devices & services → Add integration** and select
   **Carlo Gavazzi SH2WEB24**.

For manual installation, copy `custom_components/gavazzi_sh2web24` into your HA
configuration directory and restart Home Assistant.

## Setup

Enter the controller's address, Modbus TCP port (default **502**), polling interval,
and SFTP credentials. Select the lights and controls to add.

HA needs access to the controller's Modbus port and SFTP port **52325**.
Use **Reconfigure** to refresh discovery or change credentials. Leave the password
blank to keep the saved password with the same username.

## Supported entities

- Lights, dimmers and presence-simulation switches.
- Keypad inputs and LED indicators.
- Module connectivity and dimmer faults.
- Optional relay states, bus voltage/current and communication-quality diagnostics.

Room names are matched to existing HA areas and aliases. Existing assignments are
preserved.

Keypad inputs are polled every **0.5 seconds**, so short presses can be missed.
Press duration and single/double/long-press events are unavailable.

Community integration; not an official Carlo Gavazzi product.

Code: [MIT](LICENSE). Carlo Gavazzi logos are excluded from this license and belong
to Carlo Gavazzi.
