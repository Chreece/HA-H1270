# Govee H1270 Local

[![Validate](https://github.com/Chreece/HA-H1270/actions/workflows/validate.yml/badge.svg)](https://github.com/Chreece/HA-H1270/actions/workflows/validate.yml)

An independent Home Assistant custom integration for the Govee H1270, extending local Govee control with the H1270-specific matrix, main/background zones and Studio tools.

**Compatibility:** Home Assistant 2026.11.0 or newer. This integration is distributed as a custom Marketplace repository because it deliberately replaces the built-in Govee lights local integration.

## Features

- Local LAN discovery and normal light control; independent H1270 main and background lighting where supported.
- H1270 effects, matrix images and animations, strip colours, text and Studio drawing.
- Local Screen Sync with configurable UDP input and status/video diagnostics, including compatibility with the earlier HyperHDR service names.
- Optional authenticated Bluetooth operations and manual render-mode probe. Bluetooth availability and device firmware affect supported operations.
- Optional Govee Platform API key for features that require OpenAPI; normal local discovery does not require the key.
- Recorder-aware publication of fast-changing protocol diagnostics without delaying hardware controls or semantic state changes.

<!-- ha-marketplace:exclude-start -->
## Installation

[![Open Govee H1270 Local in Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=Chreece&repository=HA-H1270&category=integration)

1. Back up your Home Assistant configuration. Enable LAN Control on the fixture in the Govee app.
2. Open **Settings → Marketplace → Add from link**, paste `https://github.com/Chreece/HA-H1270`, and connect GitHub if prompted. Alternatively, use the button above.
3. Choose a published release and confirm replacement of the built-in integration when prompted. Install and restart Home Assistant.
4. Open **Settings → Devices & services**. Existing users should keep their existing Govee config entry. New users can add Govee H1270 Local.
5. Configure the optional OpenAPI key in the integration options only if you need cloud features.

<!-- ha-marketplace:exclude-end -->

The domain remains `govee_light_local` for compatibility with the existing installation. This custom integration overrides the official local Govee integration; do not install a second custom integration using the same domain. It is not eligible for the default Marketplace/HACS catalog under the core-domain-conflict rule. Users can add it from a repository link. Removing the custom integration restores Home Assistant's built-in implementation after restart; H1270-specific entities and services will no longer be supplied by it. Back up your HA configuration before replacing or removing a custom integration.

## Studio and Screen Sync

The Studio resource is provided by the integration under `/govee_light_local/h1270-studio-card.js`. Use the included Studio card and the H1270 device's Screen Sync entities. The configured UDP port must be reachable only from trusted sources; do not expose it to the internet. Use the integration's Screen Sync diagnostic action for current protocol counters, errors and source information. High-rate diagnostic attributes in entity states are sampled to reduce Recorder growth.

## Troubleshooting

- LAN discovery uses multicast UDP; check LAN Control, network reachability, and competing discovery processes.
- The integration and the official Govee local implementation cannot run as independent copies under the same domain. Avoid conflicting discovery listeners.
- If H1270-specific features are missing, confirm the model and firmware and that the full release is installed.
- Report reproducible failures in [Issues](https://github.com/Chreece/HA-H1270/issues). Include HA/integration/firmware versions, the action taken, expected and actual behavior, and redacted logs. Do not share API keys, raw account data, private device identifiers, or unredacted protocol captures.

## Development

The package lives in `custom_components/govee_light_local`. The release workflow requires the complete Studio bundle, translations, action definitions, branding, passing regression tests, Hassfest and custom-repository HACS validation. The strict catalog check is reported separately; missing repository topics may be ignored only for custom-repository releases, not for catalog submission. Versioning uses calendar versions. New releases must include matching notes in `.github/releases/`.

Based on Home Assistant's Apache-2.0 Govee local integration, with independent H1270 extensions. Not affiliated with Govee or the Home Assistant project. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
