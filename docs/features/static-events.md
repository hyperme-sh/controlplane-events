# Static client event delivery

[Plane handoff order](https://github.com/hyperme-sh/docs/blob/main/architecture/delivery-shapes.md)
and [TEST spec](https://github.com/hyperme-sh/spanopticon/pull/262).

Only the separate TEST fixture factory mounts these endpoints.
Its browser method must verify issuer, audience, client, active tenant, operation
scope and enrolled SEA principal. Its room_access method checks current forum
and room rights. Its plane method uses separate private service credentials
for the two families. Do not expose the receive route to browser tokens.

Under /api/v1/events/room-webhooks use subscribe or list with room, remove
with room and subscription, and inbox with those fields plus after. Subscription
is self-only. Receive accepts the Plane delivery without tenant. X-Room-Time
is Unix seconds within five minutes. X-Room-Signature is hex HMAC-SHA256
over tenant, period, time, period and exact request bytes with a dedicated
tenant key. Only receive retries transient upstream failures, twice at most.
Plane enforces event shape, duplicate suppression, capacity and 24-hour visibility.

Under /api/v1/events/social use consent, post and revoke with destination,
account UUID and grant UUID. Consent adds expires in Unix seconds. Post adds
text. Supply owned_account from a server-side revocable account registry,
take_post_slot from a shared limiter and authenticated cast, create_record
and sign_and_relay transports. No automatic provider retry. Revoking Plane
consent stops subsequent checks. Disconnect provider credentials separately.
No adapter is installed by default. No live provider qualification is implied.

Use controlplane_events.static_plane.Plane as the plane callable, with a private
HTTPS origin and separate room_token and social_token credentials. The adapter
selects credentials by family, refuses redirects and limits response size.

### Isolated TEST adapter

Run controlplane_events.fixture:create_fixture with a single worker. This
requires S3RCH_ACCESS_ENV=test-vm-synthetic, KEYCLOAK_ISSUER set to the
TEST realm, S3RCH_SPANOPTICON_TENANT_ID, EVENTS_PLANE_ORIGIN, the two Plane
tokens and ROOM_SENDER_KEY. The only rooms eligible for delivery are
fixture-prefixed rooms with explicit current SEA membership in the read-only
/run/fixtures/rooms.json map. No real forum or room can be subscribed.
The social account operation accepts destination only. It derives a synthetic
account per tenant, enrolled principal and destination. All three transports
are memory captures. There is no provider client or signing credential.
Only one capture per actor and destination every ten seconds is allowed.
