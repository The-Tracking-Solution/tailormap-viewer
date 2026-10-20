# YouTube video in feature info

This feature is independent of the TTS realtime layer status and selected-feature
refresh features. It needs no API, PostGIS, GeoServer or streaming-server change.

## Enable

In Admin, application components → Feature info, enable **Show a video player for
YouTube links in attributes**. Existing applications default to disabled.
The API's existing component config stores the optional `showEmbeddedVideos`
boolean; no schema migration is required.

Supported HTTPS links include YouTube `/embed/VIDEO_ID`, `/watch?v=VIDEO_ID`,
`/live/VIDEO_ID`, `/shorts/VIDEO_ID` and `youtu.be/VIDEO_ID` shortlinks. Only exact
YouTube hosts and valid 11-character video IDs are accepted. Unsupported providers
remain ordinary attribute values. Recognition is independent of attribute or
layer names; it works for the webcams layer's `url` attribute without
domain-specific code. Per-layer/attribute configuration is not yet included in this branch. Recognizing a URL does
not establish that the video exists, is live, or permits embedding.

The original attribute and filtering remain available. A player is loaded only
when the user clicks **Play video**, using a canonical youtube-nocookie.com URL
constructed from the validated ID. Arbitrary source query parameters are not
forwarded. YouTube handles playback, audio, fullscreen and source restrictions.
The **Open in YouTube** link is always available. No load event is treated as proof
of a healthy/live video; YouTube may display its own error or require another
play click. This component does not independently verify live status or latency.

Attributes are tracked by key so refreshing the same feature does not replace
its iframe. Source ID changes and selection changes (layer + feature ID) reset
the player. Stopping, disabling, closing or collapsing the desktop dialog removes
the player. Collapsing a template's attribute list also removes its players.
Reopening requires another play click. On mobile, closing the feature-info panel
destroys its content. Destroying a video component also navigates its frame to
about:blank. One player per supported attribute is possible; there is no global
single-player limit.

## Dev acceptance (not a production deployment)

Test object: Openbare ruimte → webcams → 13 / Zuid-Zuid-West, attribute `url`:
`https://www.youtube.com/embed/EH6GNSEvmQE?si=kWfiDQFORwpEKjBh`.

1. Disabled: original attributes and links behave as before.
2. Enable and select the object: Play video / Open in YouTube appear.
3. Play, audio and fullscreen work in the target browsers; size is at least
   YouTube's 200 × 200 minimum. Check narrow desktop and mobile layouts.
4. Refresh attributes/position for the same selected object without iframe
   recreation or playback interruption.
5. Select another object/layer, change/clear the URL, stop, collapse or close:
   previous playback ends. Reopen without automatic playback.
6. A blocked/unavailable YouTube video retains the external-open fallback.
7. On the combined TTS build also check #4 status/last successful fetch, selected
   feature refresh/highlight, coordinate functions and search-result location.

Browser acceptance is separate from unit tests: jsdom does not play YouTube.
No PR to Tailormap/B3Partners is part of this implementation.


## NetcamViewer Live

Supported HTTPS camera links use the exact host
live.netcamviewer.nl and the route /CAMERA-SLUG/NUMERIC-ID,
optionally ending in .html or a trailing slash.

The player URL is reconstructed from validated path segments.
Credentials, non-default ports and arbitrary source query
parameters are not accepted or forwarded.

Playback requires an explicit user action. Refreshing the
same feature and camera preserves playback. Changing the
feature, camera or provider stops playback.

Browser acceptance must verify playback, external source
links, stopping, switching, fullscreen and mobile sizing.
A loaded iframe does not establish that a camera is live.
Provider embedding restrictions must be respected.

Per-attribute video configuration is maintained separately
and requires the matching API extension when integrated.

## IPCamLive provider

IPCamLive public camera links on `ipcamlive.com` and `www.ipcamlive.com` with
one alias path segment are recognized, together with
`/player/player.php?alias=CAMERA_ALIAS` on those hosts and `g0.ipcamlive.com`.
Only HTTPS, exact hosts and no credentials or non-default ports are accepted.
The alias is limited to 1–100 ASCII letters/digits/underscores/hyphens, starting
with a letter or digit. Duplicate or empty alias parameters are rejected.

Both forms resolve to a single canonical player:
`https://g0.ipcamlive.com/player/player.php?alias=CAMERA_ALIAS&autoplay=1`.
It is loaded only after the user presses Play. Other caller-supplied query options,
fragments, stream addresses, tokens and domain overrides are not forwarded. In particular,
`controls=0` from a source link is not retained: the provider's default control settings
are used. The external link points to the canonical public camera page;
the original source attribute link also remains available.

Player identity is the validated alias, independently of the supplied supported
host or public/embed notation. A refresh with the same alias does not restart
the iframe; camera, feature and provider changes stop the previous player.

The supplied acceptance candidates are De Toko (feature 28, alias
`detokowebcam`) and Strandhotel Buren aan Zee (feature 78, alias
`strandhotelburen`). Verify both in the browser after the LT3 build/tests, and
repeat a YouTube and NetcamViewer check. URL recognition is not confirmation of
a working stream or embedding permission. Provider domain restrictions, disabled
public pages and camera availability can still prevent playback; do not bypass
these restrictions or copy temporary underlying media tokens.

## RTSP.me and StreamPartner

The video renderer also recognizes supported RTSP.me and
StreamPartner player URLs. Only validated provider URLs
are eligible for embedded playback.

Browser acceptance must cover playback, external source
links, provider switching and player cleanup.
Provider access and embedding restrictions remain applicable.
