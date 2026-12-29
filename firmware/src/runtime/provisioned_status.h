#pragma once
// Dedicated provisioned Runtime Status contract.
//
// This is deliberately not hardware_info.  Publishing hardware_info from an
// already-provisioned node is reinstall evidence at the Hub and opens a new
// lifecycle generation. Runtime Status reports only current ephemeral facts on
// nodegarden/{node_id}/runtime_status and is bound to node_generation.

#include <Arduino.h>

#include "camera/camera_service.h"

namespace ProvisionedStatus {

String topic(const String& nodeId);
String build(const String& nodeGeneration, const String& ip,
             const Camera::CameraService& camera);

}  // namespace ProvisionedStatus
