import { useLocation } from "react-router-dom";
import { JournalLiveWorkspace } from "./JournalLiveWorkspace";

export default function JournalPage() {
  const location = useLocation();
  // A Dock visit and a new deep link both start a distinct history entry.
  return <JournalLiveWorkspace key={location.key} />;
}
