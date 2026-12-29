#pragma once
// ============================================================================
//  Who owns port 80.
//
//  A one-line rule, pulled out of the WebServer so it can be executed in a
//  host test instead of reasoned about. Two listeners on one port do not
//  produce an error anybody sees: the second bind fails and that server is
//  silently dead until reboot, which is exactly the kind of defect the flash
//  pass found shipping behind source-inspection tests.
// ============================================================================

namespace Camera {

enum class PortOwner {
    None,           // nothing is listening
    CaptivePortal,  // WiFi recovery owns the port
    CameraHttp,     // the operational camera service owns the port
};

// The captive portal ALWAYS wins. It is how a user rescues a node from a bad
// network, and a camera endpoint is worthless on a node nobody can reach.
inline PortOwner portOwnerFor(bool cameraReady, bool wifiConnected,
                              bool portalActive) {
    if (portalActive) return PortOwner::CaptivePortal;
    // No camera, no listener: an endpoint that can only answer 503 is not
    // worth holding a port for.
    if (cameraReady && wifiConnected) return PortOwner::CameraHttp;
    return PortOwner::None;
}

}  // namespace Camera
