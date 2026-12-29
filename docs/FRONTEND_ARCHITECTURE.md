# NodeGarden — Frontend Architecture

> Layer 3: React SPA served as a static build from an Nginx container.
> The installed application uses the FastAPI HTTP API and one WebSocket per tab.
> [Explore](../frontend/src/app/App.tsx) loads its own read-only examples separately.
> No SSR, no framework layer.
>
> **Scope:** how the frontend is *built* — delivery, state ownership, the
> WebSocket contract, and the API client.
>
> **Not in scope:** which pages exist, what each screen is for, sidebar order
> and drill-down structure. Those are decided in
> `docs/frontend/Frontend_Information_Architecture.md`, which is the authority
> for routing and navigation. Visual tokens, type and color live in
> `docs/frontend/nodegarden_DESIGN_PRINCIPLES_v0.1.md` and
> `docs/frontend/DESIGN_TOKENS.md`. Alert Rule, Episode, projection, and
> lifecycle ownership are frozen in
> `docs/frontend/ALERT_LIFECYCLE_CONTRACT.md`. Journal responsibility, its
> Alpha presentation, the Expectation model and hub-time authority are frozen
> in `docs/frontend/JOURNAL_CONTRACT.md`. Fleet responsibility, the Setup /
> Operational split, the backend-owned Operator Verdict and its reason
> taxonomy, and the query-cost invariant are frozen in
> the [Fleet contract](frontend/FLEET_CONTRACT.md). Hardware reads
> [`GET /api/fleet`](api_endpoints.md#fleet--apifleet) through
> [`useFleet`](../frontend/src/hooks/useFleet.ts), including the optional
> server-side attention filter.

For runtime behavior, the following rules supersede earlier descriptions
in Fleet, Node Detail and the information architecture.

- **Firmware.** Node Info can open Firmware review for one device.
  [Controlled V1 admission](api_endpoints.md#current-ota-behavior) requires
  a fresh eligible session. There is no general offline queue. A pending
  or sent configuration command blocks a new update.
- **Remove from Hub.** Removal permanently deletes [owned camera media](CAMERA_RUNTIME_CONTRACT.md#24-camera-media-ownership)
  across reinstalls. Even a [failed attempt](api_endpoints.md#registration-removal)
  can delete files. Never assume
  automatic rediscovery, restoration or a history merge.

---

## Delivery

- **React + TypeScript**, built by **Vite**.
- The build is a **static artifact** copied into an Nginx image. Nginx serves
  the SPA and reverse-proxies the API and WebSocket to FastAPI — the browser
  talks to one origin.
- No server-side rendering, no Next.js/Remix layer.

`frontend/nginx.conf` defines the contract:

| Location | Behaviour |
|---|---|
| `/` | `try_files $uri $uri/ /index.html` — SPA fallback, so deep links survive a refresh |
| `/api/` | proxied to `http://fastapi:8000` |
| `/ws` | proxied to `http://fastapi:8000` with `Upgrade`/`Connection` headers and `proxy_read_timeout 3600s` |
| `/nginx-health` | `204`, access log off — container health check |

The root [`.dockerignore`](../.dockerignore) excludes `frontend/dist/`.
The image builds its own assets. [Check the served bundle](dev/local-stack.md#verify-what-nginx-is-actually-serving)
when testing a change.

---

## State ownership

Three tiers, deliberately kept distinct:

- **Server state → TanStack Query.** Every value that originates in the hub.
  Query handles caching, deduplication, background refetch and staleness.
- **Shared providers.** [Installation](../frontend/src/app/Installation.tsx)
  wraps the router with `QueryProvider` and `WebSocketProvider`. Both entry
  points use `ThemeContext`. The [theme store](../frontend/src/hooks/themeStore.ts)
  keeps changes temporary in Explore or when storage is unavailable.
- **View state.** Components hold local inputs. Routes and query parameters
  also carry selections. For example, `focus` and `compare` identify two channels
  on the [readings board](../frontend/src/features/nodes/ReadingsTab.tsx)
  shared by Garden, System and Node Detail.

---

## WebSocket contract

```
REST is the source of truth.
WebSocket is the live notification layer.
```

- The client sends only `subscribe` and `unsubscribe`. Every write, command
  and mutation goes through REST.
- **There is no replay.** Events missed while disconnected are gone. On
  reconnect the client re-subscribes its active channels and then invalidates
  broadly, because it cannot know what it missed.

### Connection

- One multiplexed connection per browser tab to `/ws`. The hub replies
  `{"type": "connected", "session_id": "..."}` on open.
- **Keepalive is native WebSocket ping/pong, driven by the server.** Uvicorn
  runs with `--ws-ping-interval 30 --ws-ping-timeout 10`
  (`hub/Dockerfile`). The client sends no application-level heartbeat.
- Reconnect uses exponential backoff: `WS_RECONNECT_BASE_MS` (1s) doubled per
  attempt, capped at `WS_RECONNECT_MAX_MS` (30s), both in `lib/constants.ts`.

### Subscriptions

- Channels are **exact-match only** — `data:dd1e3f`, never `data:*`.
- The provider **reference-counts** subscriptions. A component subscribes on
  mount and releases on unmount; the provider unsubscribes when the count
  reaches zero.
- Subscribe/unsubscribe batches are flushed in a `queueMicrotask`, so a page
  transition that unmounts one screen and mounts another does not produce
  subscribe/unsubscribe churn on the wire.

### Event dispatch

- [Event rules](../frontend/src/providers/wsEventMap.ts) identify queries
  to invalidate. The [provider](../frontend/src/providers/WebSocketProvider.tsx)
  also dispatches to listeners. On `node_removed` it clears node queries
  only when the cached registration matches the event. Otherwise it
  invalidates the node snapshot.
- [Query invalidation](../frontend/src/providers/queryInvalidation.ts)
  can group refetches by key for readings, configuration sync and OTA
  operations. The client re-reads operation status from the Hub.

---

## API client

Four tiers, each with one job:

```
Component
  → React Query hook     query keys, cache, loading/error state
    → typed API function parameter mapping, response typing
      → fetch wrapper    base URL, headers, error normalisation
        → HTTP to FastAPI
```

### Wrapper

Native `fetch`, no Axios. `api/client.ts` exports four entry points:

| Function | Use |
|---|---|
| `apiJsonRequest()` | normal JSON REST calls |
| `apiUploadRequest()` | multipart uploads (firmware) — the browser sets the boundary |
| `apiBlobRequest()` | binary downloads (firmware image, timelapse video) |
| `apiStreamUrl()` | builds a URL for `<img>`-style consumption (MJPEG camera stream); not fetched through the wrapper |

`204 No Content` resolves to `undefined` rather than being parsed. Error
bodies that are not JSON — an Nginx `502`, for instance — are handled without
throwing a parse error.

### Errors

Every failure is normalised into an `ApiClientError` carrying a `kind`
discriminator, `status`, `message`, and optional `code`/`details`:

| Kind | Status | Meaning |
|---|---|---|
| `validation` | 422 | field-level validation failed |
| `conflict` | 409 | action conflicts with current state |
| `not_found` | 404 | resource does not exist |
| `bad_request` | 400 | malformed or semantically invalid |
| `service_unavailable` | 503 | a backend dependency is down |
| `server_error` | 500 | bug in FastAPI |
| `gateway` | 502/504 | Nginx up, FastAPI unreachable or too slow |
| `network` | — | no HTTP response at all |

Separating `gateway` from `network` is what lets the UI be specific instead of
saying "something went wrong":

- `network` → "Hub not reachable" (Nginx itself is not answering)
- `gateway` 502 → "Hub is restarting" (Nginx up, FastAPI down)
- `gateway` 504 → "Hub is busy" (FastAPI too slow)
- `service_unavailable` → "Telemetry temporarily unavailable" (FastAPI up,
  InfluxDB or SQLite down)

### Types and naming

Response types mirror the backend wire format (`snake_case`). Function
parameters use `camelCase`, and each API function maps between them
explicitly — there is no automatic transformation.

**Known limitation.** After a configuration rejection the Node Detail
summary can lack `reject_reason` even when [Configuration](../frontend/src/features/nodes/ConfigTab.tsx)
shows the stored `command.ack_reason`. A missing reason does not imply
acceptance. See the [configuration API](api_endpoints.md#node-config--apinodesnode_idconfig).

### Query keys

Keys come from per-domain factories, never ad-hoc arrays:

```typescript
export const nodeKeys = {
  all:        ["nodes"] as const,
  lists:      () => [...nodeKeys.all, "list"] as const,
  detail:     (id: string) => [...nodeKeys.all, "detail", id] as const,
  discovered: () => [...nodeKeys.all, "discovered"] as const,
};
```

The factories are the shared vocabulary between hooks, mutations and
`wsEventMap.ts`, which imports them directly.

### Invalidation

A mutation invalidates the families it directly affects. **Cross-cutting
invalidation is the WebSocket handler's job**, not duplicated into every
mutation callback — that way the result is identical whether the change
originated in this tab or another one.

---

## Component structure

Feature-based: `features/{domain}/` holds the pages and components for one
domain, `api/` holds React-free fetch functions, `hooks/` wraps them in Query,
`components/` holds shared UI, `lib/` holds utilities, `app/` holds the shell
and router.

Four rules decide where code goes:

- **One job per component.** If describing it needs an "and", split it.
- **Pages are thin orchestrators.** They call hooks, handle
  loading/error/empty, and compose children. Detailed rendering lives in the
  children.
- **Props down, events up.** API calls belong in pages or hooks, never in
  deeply nested UI.
- **Shared means two or more consumers.** A component earns its place in
  `components/` only when a second feature needs it; until then it stays in
  its feature folder.

---

## Deferred

- **Separate path segments for onboarding steps** such as `/onboarding/:nodeId/pins`.
  The [guided setup](../frontend/src/features/onboarding/OnboardingWizard.tsx)
  runs in the Hardware shell at `/onboarding/:nodeId` and uses the `step`
  query parameter.
