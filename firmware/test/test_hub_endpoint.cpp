// Host unit test for the Hub endpoint recovery contract.
// Run:  g++ -std=c++17 -I test/shim -I include -I src \
//           test/test_hub_endpoint.cpp src/net/hub_endpoint.cpp -o /tmp/t && /tmp/t
//
// The documented contract is "stored address -> mDNS fallback -> reconnect ->
// persist the confirmed address". Before this existed, a node whose Hub
// changed IP had to be re-flashed: the firmware retried one address forever.
//
// The dangerous half of the fix is not the lookup, it is everything the
// lookup must NOT do — resolve before WiFi is up, query in a tight loop,
// overwrite a working endpoint with a failed resolution, or write an address
// to NVS that never actually carried a connection. Those are the cases
// below, driven through the real state machine rather than grepped for.

#include <cstdio>

#include "net/hub_endpoint.h"

using namespace HubEndpoint;

static int failures = 0;

static void check(const char* name, bool ok) {
    std::printf("%-72s %s\n", name, ok ? "OK" : "FAIL");
    if (!ok) failures++;
}

static Timing fastTiming() {
    Timing t;
    t.staleAfterMs    = 30000;
    t.retryIntervalMs = 60000;
    return t;
}

// Run the machine forward without ever asking for a resolution, so a test
// can say "half an hour of healthy operation" in one line.
static void runHealthy(Recovery& r, uint32_t& now, uint32_t forMs, uint32_t stepMs = 1000) {
    const uint32_t end = now + forMs;
    while (now < end) {
        now += stepMs;
        r.tick(/*wifi=*/true, /*mqtt=*/true, now);
    }
}

int main() {
    std::printf("-- hub endpoint recovery --\n");

    // ── A. A healthy primary endpoint never triggers discovery ──
    {
        Recovery r;
        uint32_t now = 1000;
        r.begin("192.168.1.50", now, fastTiming());
        bool asked = false;
        for (int i = 0; i < 3600; i++) {   // an hour of healthy operation
            now += 1000;
            if (r.tick(true, true, now) == Action::ResolveFallback) asked = true;
        }
        check("healthy MQTT never asks for the mDNS fallback", !asked);
        check("healthy MQTT keeps the provisioned address",
              r.activeHost() == "192.168.1.50");
        check("healthy MQTT is not 'recovered'", !r.usingRecoveredHost());
        String ignored;
        check("healthy MQTT persists nothing", !r.takePersistRequest(ignored));
        check("healthy MQTT changes no endpoint", !r.takeEndpointChange(ignored));
    }

    // ── mDNS is never started before WiFi is up ──
    {
        Recovery r;
        uint32_t now = 1000;
        r.begin("192.168.1.50", now, fastTiming());
        bool asked = false;
        for (int i = 0; i < 3600; i++) {
            now += 1000;
            if (r.tick(/*wifi=*/false, /*mqtt=*/false, now) == Action::ResolveFallback)
                asked = true;
        }
        check("no WiFi -> never resolves (that is WifiManager's problem)", !asked);
    }

    // ── The outage window restarts after a WiFi drop ──
    {
        Recovery r;
        uint32_t now = 1000;
        r.begin("192.168.1.50", now, fastTiming());
        now += 1000; r.tick(true, false, now);      // MQTT down, WiFi up
        now += 25000; r.tick(true, false, now);     // 25s in, not yet stale
        now += 1000; r.tick(false, false, now);     // WiFi drops
        now += 1000;
        Action a = r.tick(true, false, now);        // WiFi back
        check("a WiFi drop restarts the staleness window", a == Action::Idle);
    }

    // ── B. A stale primary plus a good lookup reconnects ──
    {
        Recovery r;
        uint32_t now = 1000;
        r.begin("192.168.1.50", now, fastTiming());

        now += 1000;
        check("first tick of an outage only starts the clock",
              r.tick(true, false, now) == Action::Idle);
        now += 20000;
        check("20s of MQTT downtime is not yet a stale address",
              r.tick(true, false, now) == Action::Idle);
        now += 15000;   // 35s total
        check("past the window, the fallback is requested",
              r.tick(true, false, now) == Action::ResolveFallback);

        r.onResolved("192.168.1.77", now);
        String host;
        check("a successful lookup hands back a new endpoint",
              r.takeEndpointChange(host) && host == "192.168.1.77");
        check("the endpoint change is delivered exactly once",
              !r.takeEndpointChange(host));
        check("the active host is the recovered one",
              r.activeHost() == "192.168.1.77");
        check("the recovered host is flagged as such", r.usingRecoveredHost());
        check("nothing is persisted before the address has connected",
              !r.takePersistRequest(host));

        // The reconnect succeeds.
        now += 1000;
        r.tick(true, true, now);
        check("D. a recovered address that connected is persisted",
              r.takePersistRequest(host) && host == "192.168.1.77");
        check("the persist request is delivered exactly once",
              !r.takePersistRequest(host));
        check("the recovered address becomes the provisioned one",
              r.provisionedHost() == "192.168.1.77");
        check("and is no longer treated as a recovery",
              !r.usingRecoveredHost());

        // It is now the primary, and it self-heals again if it too goes bad.
        runHealthy(r, now, 60000);
        check("no repeat persist while it keeps working",
              !r.takePersistRequest(host));
        now += 1000; r.tick(true, false, now);
        now += 35000;
        check("the recovered address self-heals in turn",
              r.tick(true, false, now) == Action::ResolveFallback);
    }

    // ── C. A failed lookup changes nothing and backs off ──
    {
        Recovery r;
        uint32_t now = 1000;
        r.begin("192.168.1.50", now, fastTiming());
        now += 1000;  r.tick(true, false, now);
        now += 35000;
        check("the fallback is requested", r.tick(true, false, now) == Action::ResolveFallback);

        r.onResolveFailed(now);
        String host;
        check("a failed lookup changes no endpoint", !r.takeEndpointChange(host));
        check("a failed lookup persists nothing", !r.takePersistRequest(host));
        check("a failed lookup keeps the known-good address",
              r.activeHost() == "192.168.1.50");
        check("a failed lookup does not claim recovery", !r.usingRecoveredHost());

        // And it does not turn into a tight query loop.
        int asks = 0;
        for (int i = 0; i < 600; i++) {   // ten minutes, one tick a second
            now += 1000;
            if (r.tick(true, false, now) == Action::ResolveFallback) {
                asks++;
                r.onResolveFailed(now);
            }
        }
        check("a Hub that stays off is queried on a backoff, not in a loop",
              asks > 0 && asks <= 11);
    }

    // ── An empty or unchanged resolution is not an endpoint change ──
    {
        Recovery r;
        uint32_t now = 1000;
        r.begin("192.168.1.50", now, fastTiming());
        now += 1000;  r.tick(true, false, now);
        now += 35000; r.tick(true, false, now);

        r.onResolved("", now);
        String host;
        check("an empty resolution is not an endpoint change",
              !r.takeEndpointChange(host));
        check("an empty resolution keeps the known-good address",
              r.activeHost() == "192.168.1.50");

        now += 61000;
        check("and the backoff still applies to it",
              r.tick(true, false, now) == Action::ResolveFallback);
        r.onResolved("192.168.1.50", now);   // mDNS agrees with what we have
        check("resolving to the address we already use is not a change",
              !r.takeEndpointChange(host));
        check("...and is not recorded as a recovery", !r.usingRecoveredHost());
        check("...and is not persisted", !r.takePersistRequest(host));
    }

    // ── E. Reboot uses the persisted state ──
    {
        Recovery first;
        uint32_t now = 1000;
        first.begin("192.168.1.50", now, fastTiming());
        now += 1000;  first.tick(true, false, now);
        now += 35000; first.tick(true, false, now);
        first.onResolved("10.0.0.9", now);
        now += 1000;  first.tick(true, true, now);
        String persisted;
        first.takePersistRequest(persisted);

        // Reboot: NVS now holds what the previous run confirmed.
        Recovery second;
        uint32_t now2 = 0;
        second.begin(persisted, now2, fastTiming());
        check("after reboot the confirmed address is the primary",
              second.activeHost() == "10.0.0.9");
        check("after reboot nothing is pending", !second.usingRecoveredHost());
        bool asked = false;
        for (int i = 0; i < 600; i++) {
            now2 += 1000;
            if (second.tick(true, true, now2) == Action::ResolveFallback) asked = true;
        }
        check("after reboot a working primary needs no fallback", !asked);
    }

    // ── An unconfirmed recovery does not survive a reboot ──
    // NVS is written only after the recovered address carries a connection,
    // so a wrong answer — a Hub that answers mDNS on an address the node
    // cannot route to, say — cannot poison the stored endpoint. The node
    // comes back on the last address that actually worked.
    {
        Recovery r;
        uint32_t now = 1000;
        r.begin("192.168.1.50", now, fastTiming());
        now += 1000;  r.tick(true, false, now);
        now += 35000; r.tick(true, false, now);
        r.onResolved("172.18.0.1", now);      // an address the node cannot reach
        String host;
        r.takeEndpointChange(host);
        check("the node tries the recovered address", r.activeHost() == "172.18.0.1");
        check("but nothing has been persisted", !r.takePersistRequest(host));
        check("the provisioned address is still what NVS holds",
              r.provisionedHost() == "192.168.1.50");

        // It does not connect either, so the search continues on the backoff.
        now += 1000;  r.tick(true, false, now);
        now += 61000;
        check("a recovered address that never connects is retried, not trusted",
              r.tick(true, false, now) == Action::ResolveFallback);

        // Reboot: NVS still holds the last CONFIRMED address.
        Recovery afterReboot;
        uint32_t t = 0;
        afterReboot.begin(r.provisionedHost(), t);
        check("after reboot the node is back on the last confirmed address",
              afterReboot.activeHost() == "192.168.1.50");
    }

    // ── F. Explicit provisioning stays compatible ──
    {
        // A node re-provisioned with a hostname rather than an IP behaves
        // identically: the provisioned value is used as-is and first.
        Recovery r;
        uint32_t now = 1000;
        r.begin("hub.example.lan", now, fastTiming());
        check("a provisioned hostname is used verbatim",
              r.activeHost() == "hub.example.lan");
        bool asked = false;
        for (int i = 0; i < 600; i++) {
            now += 1000;
            if (r.tick(true, true, now) == Action::ResolveFallback) asked = true;
        }
        check("a working provisioned hostname is never second-guessed", !asked);

        // Discovery is the fallback for it too, and it never *becomes* the
        // primary by default.
        check("the fallback name is the appliance identity",
              String(fallbackName()) == "nodegarden.local");
        check("the query form drops the .local suffix the API does not want",
              String(fallbackQueryName()) == "nodegarden");
    }

    // ── millis() rollover ──
    {
        Recovery r;
        uint32_t now = 0xFFFFFF00;   // ~4s before the 49-day wrap
        r.begin("192.168.1.50", now, fastTiming());
        now += 1000;  r.tick(true, false, now);
        now += 35000;                // wraps through zero
        check("the staleness window survives the millis() rollover",
              r.tick(true, false, now) == Action::ResolveFallback);
    }

    std::printf("\n%s (%d failure%s)\n", failures ? "FAILED" : "PASSED",
                failures, failures == 1 ? "" : "s");
    return failures ? 1 : 0;
}
