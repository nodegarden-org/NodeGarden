import { useLocation } from "react-router-dom";
import { entryId } from "../../hooks/useEntryState";

// Share the arrangement across an explicit tab round trip. Fresh dock
// visits and Firmware's Attention shortcut start a separate Workshop.
export function useWorkshopScope() {
  const location = useLocation();
  const scope = location.state?.workshopScope;
  return typeof scope === "string" ? scope : entryId(location);
}
