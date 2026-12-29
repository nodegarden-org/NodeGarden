// Host unit test for port-80 ownership between the captive portal and the
// operational camera HTTP service.
// Run:  g++ -std=c++17 -I test/shim -I include -I src \
//           test/test_camera_port_ownership.cpp -o /tmp/t && /tmp/t
//
// Two servers binding port 80 is a defect with no symptom: the loser's bind
// simply fails and it is dead for the rest of the boot. The rule is therefore
// a value, not an arrangement of if-statements inside a WebServer callback,
// and this walks the whole state space of it.
//
// The frozen Flash/Recovery contract depends on the portal: it is how a user
// rescues a node from a bad network. So the portal wins every contested case,
// and the assertions below say so explicitly rather than by omission.

#include <cstdio>

#include "camera/camera_port_owner.h"

using namespace Camera;

static int failures = 0;

static void check(const char* name, bool ok) {
    std::printf("%-70s %s\n", name, ok ? "OK" : "FAIL");
    if (!ok) failures++;
}

int main() {
    std::printf("-- port 80 ownership --\n");

    // Provisioning / recovery: the portal is up. Nothing else may listen,
    // whatever the camera's state.
    check("portal up, camera ready -> portal owns the port",
          portOwnerFor(true, false, true) == PortOwner::CaptivePortal);
    check("portal up on a node that also has WiFi -> still the portal",
          portOwnerFor(true, true, true) == PortOwner::CaptivePortal);
    check("portal up, no camera -> portal owns the port",
          portOwnerFor(false, false, true) == PortOwner::CaptivePortal);

    // Normal provisioned operation: the portal is gone, the camera works.
    check("portal down, WiFi up, camera ready -> camera HTTP owns the port",
          portOwnerFor(true, true, false) == PortOwner::CameraHttp);

    // A non-camera node never opens the port at all.
    check("a sensor-only node never starts an operational HTTP service",
          portOwnerFor(false, true, false) == PortOwner::None);

    // A camera-capable node whose camera failed also does not: there is
    // nothing behind the endpoint but a 503.
    check("a failed camera does not hold the port",
          portOwnerFor(false, true, false) == PortOwner::None);

    // Between networks nobody listens.
    check("no WiFi and no portal -> nobody owns the port",
          portOwnerFor(true, false, false) == PortOwner::None);

    // The transition that matters: a working camera node loses WiFi and drops
    // into recovery. Ownership must move to the portal, never overlap.
    PortOwner running   = portOwnerFor(true, true, false);
    PortOwner dropping  = portOwnerFor(true, false, false);
    PortOwner recovery  = portOwnerFor(true, false, true);
    PortOwner recovered = portOwnerFor(true, true, false);
    check("running node serves the camera", running == PortOwner::CameraHttp);
    check("losing WiFi releases the port before recovery starts",
          dropping == PortOwner::None);
    check("recovery hands the port to the portal",
          recovery == PortOwner::CaptivePortal);
    check("reconnecting hands it back to the camera",
          recovered == PortOwner::CameraHttp);

    // Exhaustive: no input combination ever names two owners, and the portal
    // is never displaced.
    bool portalAlwaysWins = true;
    for (int camera = 0; camera <= 1; camera++) {
        for (int wifi = 0; wifi <= 1; wifi++) {
            const PortOwner owner = portOwnerFor(camera, wifi, /*portal=*/true);
            if (owner != PortOwner::CaptivePortal) portalAlwaysWins = false;
        }
    }
    check("across every state, an active portal keeps the port",
          portalAlwaysWins);

    std::printf("\n%s (%d failure%s)\n",
                failures ? "TESTS FAILED" : "ALL TESTS PASSED",
                failures, failures == 1 ? "" : "s");
    return failures ? 1 : 0;
}
