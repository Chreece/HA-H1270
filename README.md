# Govee H1270 Local

[![Validate](https://github.com/Chreece/HA-H1270/actions/workflows/validate.yml/badge.svg)](https://github.com/Chreece/HA-H1270/actions/workflows/validate.yml)

An independent Home Assistant custom integration for the Govee H1270, extending local Govee control with the H1270-specific matrix, main/background zones and Studio tools.

**Initial import status:** the Python source has been imported, but the original Studio frontend and translation/service assets must be restored before installation. No incomplete release will be published.

## Features

- Local LAN discovery and normal light control; independent H1270 main and background lighting where supported.
- H1270 effects, matrix images and animations, strip colours, text and Studio drawing.
- Local Screen Sync with configurable UDP input and status/video diagnostics, including compatibility with the earlier HyperHDR service names.
- Optional authenticated Bluetooth operations and manual render-mode probe. Bluetooth availability and device firmware affect supported operations.
- Optional Govee Platform API key for features that require OpenAPI; normal local discovery does not require the key.
- Recorder-aware publication of fast-changing protocol diagnostics without delaying hardware controls or semantic state changes.

## Install after the first validated release

Requires Home Assistant 2026.11.0 or newer (Govee LAN API 3.3.1 or later).

1. Enable LAN Control for the fixture in the Govee app and ensure Home Assistant can reach it on the local network.
2. In HACS, open the menu, select **Custom repositories**, enter `https://github.com/Chreece/HA-H1270` and choose **Integration**.
3. Download the released Govee H1270 Local integration and restart Home Assistant.
4. Open **Settings → Devices & services**. Existing users should retain the existing Govee config entry. New users add Govee H1270 Local (the local discovery flow).
5. Configure the optional OpenAPI key in the integration options only if you need cloud features.

The domain remains `govee_light_local` for compatibility with the existing installation. This custom integration overrides the official local Govee integration; do not install a second custom integration using the same domain. It is not eligible for the HACS default catalog under the core-domain-conflict rule. Removing the custom integration restores Home Assistant's built-in implementation after restart; H1270-specific entities and services will no longer be supplied by it. Back up your HA configuration before replacing or removing a custom integration.

## Studio and Screen Sync

The Studio resource is provided by the integration under `/govee_light_local/h1270-studio-card.js`. Use the included Studio card and the H1270 device's Screen Sync entities. The configured UDP port must be reachable only from trusted sources; do not expose it to the internet. Use the integration's Screen Sync diagnostic action for current protocol counters, errors and source information. High-rate diagnostic attributes in entity states are sampled to reduce Recorder growth.

## Troubleshooting

- LAN discovery uses multicast UDP; check LAN Control, network reachability, and competing discovery processes.
- The integration and the official Govee local implementation cannot run as independent copies under the same domain. Avoid conflicting discovery listeners.
- If H1270-specific features are missing, confirm the model and firmware and that the full release is installed.
- Report reproducible failures in [Issues](https://github.com/Chreece/HA-H1270/issues). Include HA/integration/firmware versions, the action taken, expected and actual behavior, and redacted logs. Do not share API keys, raw account data, private device identifiers, or unredacted protocol captures.

## Development

The package lives in `custom_components/govee_light_local`. The release workflow requires the complete Studio bundle, English translations, action definitions, branding and passing checks. Versioning uses calendar versions. New releases must include matching notes in `.github/releases/`.

Based on Home Assistant's Apache-2.0 Govee local integration, with independent H1270 extensions. Not affiliated with Govee or the Home Assistant project. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
