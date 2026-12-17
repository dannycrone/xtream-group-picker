# Xtream Group Picker

Lightweight Home Assistant OS app providing one local Xtream login for ARVIO.

[Add repository to Home Assistant](https://my.home-assistant.io/redirect/supervisor_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fdannycrone%2Fxtream-group-picker)

## Install

1. Add `https://github.com/dannycrone/xtream-group-picker` in Home Assistant Settings → Apps → App store → menu → Repositories.
2. Find **Xtream Group Picker** and install. Home Assistant builds the image locally; amd64 and aarch64 are supported.
3. Enter your provider base URL, username and password in the app Configuration. Choose separate local player credentials. The player password must contain at least 12 letters, digits, underscores or hyphens and differ from the provider password.
4. Start the app and open its Web UI. Live groups start unselected. Fetch and review the actual provider groups and channel counts before saving your choices.
5. In ARVIO create one Xtream entry with `http://YOUR_HA_LAN_IP:8099` and your local player credentials. Enable Live, Movies, Series and IPTV VOD streams. No separate M3U entry is needed.
6. Run Refresh TV Data in ARVIO after saving filters.

## Filters

Live TV groups filter both the channel list and XMLTV guide, preserving original channel IDs. Search, include/exclude shown results, and Selected only let you review the lineup.

Movies and Series have independent category and language controls. By default all their categories and languages remain available. **English-labelled titles only** allows explicitly EN-prefixed provider titles (including 4K-EN); it excludes DE, ES, PT and unlabelled releases. Provider labels are not a guarantee of the audio language. Individual episodes remain available for included series.

The summary shows titles available to ARVIO after both filters. Empty categories are hidden by default; this is only a display option and does not change saved choices.

## Refresh and playback

Provider refresh defaults to 12 hours and is configurable from 1 to 168 hours. Fetch now queues a refresh. Last successful refresh and errors appear in the UI. Failed imports retain last good data. Saving selections recalculates the lineup from cache without downloading the provider catalogue.

Playback redirects to the provider, so Home Assistant does not relay or transcode video. No database server is required. Live catch-up is disabled. Keep the player port on your trusted LAN; use Home Assistant ingress for administration. Credentials are entered only in app configuration and are not included in this repository. Upstream playback URLs are visible to the player.

## Existing local installations

This GitHub app is a separate installation from the original Local app. Do not uninstall the Local app or run both on port 8099. Migration requires copying saved selections and app configuration first; adding this repository alone leaves the current installation untouched.

## Development

Python standard library only. Run `python -m unittest discover -s xtream_group_picker -p test_picker.py -v`.
