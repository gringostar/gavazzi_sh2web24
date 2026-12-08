# Carlo Gavazzi SH2WEB24

[![Validate](https://github.com/gringostar/gavazzi_sh2web24/actions/workflows/validate.yaml/badge.svg)](https://github.com/gringostar/gavazzi_sh2web24/actions/workflows/validate.yaml)
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=gringostar&repository=gavazzi_sh2web24&category=integration)


[![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=gringostar&repository=gavazzi_sh2web24&category=integration)

Home Assistant integration for the Carlo Gavazzi SH2WEB24 Smart House controller.
Other controller models are not supported.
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
and configuration source:

- **Driver XML:** upload `Driver.xml` downloaded with SH Tool (max. 2 MB). No credentials or
  SFTP access are needed. Use a current file from the controller you are connecting to.
- **SFTP:** enter the controller's SFTP credentials to retrieve its configuration.

Select the lights and controls to add. HA needs access to the controller's Modbus
port; SFTP setup also needs port **52325**. Configured connection attributes require
SFTP discovery because they come from a separate configuration file.

After changing the controller configuration, use **Reconfigure** to upload an updated
file or refresh SFTP discovery. You can also change source there; switching to Driver
XML removes saved SFTP credentials. For SFTP, leave the password blank to keep it
with the same username.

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
