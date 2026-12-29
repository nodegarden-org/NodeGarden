import { useState } from "react";
import type { FlashContext } from "../../api/firmware";
import { boardGuidance, isStandardFlashBoard } from "./boardGuidance";

type Props = {
  profiles: FlashContext["board_profiles"];
  value: string;
  onChange: (boardProfileId: string) => void;
};

/**
 * Which board is in the user's hand.
 *
 * Chosen by the user, deliberately. There is no automatic board detection and
 * this must not pretend otherwise: the USB-serial bridge chip a hub can see
 * says nothing about which board the ESP32 is soldered to, and a wrong guess
 * here writes the wrong pin map onto a Node.
 *
 * What this offers instead is recognition help — how many pins, what the
 * board is usually called, what is printed on it. That is guidance, not a
 * second source of truth: every hardware fact still comes from the board
 * profile the hub owns, and nothing here derives pin capability.
 */
export function BoardPicker({ profiles, value, onChange }: Props) {
  const [showHelp, setShowHelp] = useState(false);

  // Boards without qualified firmware stay out of the standard path rather
  // than appearing as a supported choice. ESP32-CAM is in since real hardware
  // accepted it, and carries its camera-only role so it never reads as a
  // general-purpose sensor board.
  const standard = profiles.filter((p) => isStandardFlashBoard(p.board_profile_id));

  return (
    <fieldset className="fp-field fp-board-picker">
      <legend className="fp-label">Board</legend>

      <div className="fp-board-options">
        {standard.map((profile) => {
          const guidance = boardGuidance(profile.board_profile_id);
          const inputId = `fp-board-${profile.board_profile_id}`;
          return (
            <div key={profile.board_profile_id} className="fp-board-option">
              <input
                type="radio"
                id={inputId}
                name="fp-board"
                value={profile.board_profile_id}
                checked={value === profile.board_profile_id}
                onChange={() => onChange(profile.board_profile_id)}
              />
              <label htmlFor={inputId}>
                <span className="fp-board-name">{profile.display_name}</span>
                {guidance?.role && (
                  <span className="fp-board-role">{guidance.role}</span>
                )}
                {guidance && (
                  <>
                    <span className="fp-board-pins">{guidance.pinCount} pins</span>
                    <span className="fp-board-hint">{guidance.hint}</span>
                  </>
                )}
              </label>
            </div>
          );
        })}
      </div>

      <button
        type="button"
        className="fp-link-btn"
        aria-expanded={showHelp}
        aria-controls="fp-board-help"
        onClick={() => setShowHelp((shown) => !shown)}
      >
        I'm not sure which board I have
      </button>

      {showHelp && (
        <div id="fp-board-help" className="fp-board-help">
          <p>
            Count the pins along one long edge and double it — that number is
            printed nowhere, but it tells the boards apart immediately.
          </p>
          <ul>
            {standard.map((profile) => {
              const guidance = boardGuidance(profile.board_profile_id);
              if (!guidance) return null;
              return (
                <li key={profile.board_profile_id}>
                  <strong>{profile.display_name}</strong> — {guidance.recognise}
                </li>
              );
            })}
          </ul>
          <p className="fp-hint">
            Picking the wrong one does not damage anything, but the Node will
            look for its sensors on the wrong pins. You can reflash it with the
            right board afterwards.
          </p>
        </div>
      )}
    </fieldset>
  );
}
