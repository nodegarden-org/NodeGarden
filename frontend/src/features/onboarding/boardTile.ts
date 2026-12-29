import { boardGuidance } from "../firmware/boardGuidance";
import { boardProfileMotif } from "../illustrations/catalog";
import { boardArt } from "./hardware/wiringCatalog";

export type Profile = { board_profile_id: string; display_name: string };
// Only catalogued boards are offered. Recognition cues and the picture are
// descriptive. Planning and camera support always come from the hub.
export function boardTile(profile: Profile) {
  const id = profile.board_profile_id;
  const guidance = boardGuidance(id);
  const name = profile.display_name;
  const motif = boardProfileMotif(id);
  const label = motif.id === "board.default" ? name : motif.label;
  const [model, variant] = label.split(" · ");
  return {
    id, name, label, art: boardArt(id), guidance,
    model: id === "bp_firebeetle" ? "FireBeetle ESP32" : model,
    variant: id === "bp_firebeetle" ? name : id === "bp_esp32cam" ? "AI-Thinker, camera" : variant ?? "",
  };
}
