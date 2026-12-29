/**
 * The per-setting save lifecycle, as a pure state machine.
 *
 * Settings has no page-wide Save: each control commits on its own, and one of
 * them can delete a grower's camera history. The rules that decide whether a
 * submit becomes a `PATCH`, becomes a confirmation, or becomes nothing at all
 * therefore live here rather than inside an event handler — a reducer can be
 * driven through every path in a test, an onChange cannot.
 *
 * The reducer never performs a write. It returns an effect describing the write
 * it wants, so "cancel issued no PATCH" is an assertion about a value rather
 * than about a spy.
 */

import {
  requiresRetentionConfirmation,
  validateNumberDraft,
} from "./settingsModel";
import type {
  ChoiceSettingDefinition,
  NumberSettingDefinition,
} from "./settingsInventory";

export type EditableDefinition = NumberSettingDefinition | ChoiceSettingDefinition;

export type SettingValue = number | string;

export const CUSTOM_OPTION = "__custom__";

export type FieldStatus =
  | { kind: "idle" }
  | { kind: "saving" }
  | { kind: "saved"; warning: string | null }
  | { kind: "error"; message: string };

export type FieldState = {
  /** null means "follow stored truth" — the draft reconciles on every refetch. */
  draft: SettingValue | null;
  custom: { open: boolean; text: string };
  confirm: { from: number; nextValue: number } | null;
  status: FieldStatus;
  validation: string | null;
};

export type FieldEvent =
  | { type: "select"; value: string }
  | { type: "custom-input"; text: string }
  | { type: "submit" }
  | { type: "cancel" }
  | { type: "confirm" }
  | { type: "dismiss-confirm" }
  | { type: "save-succeeded"; warning: string | null }
  | { type: "save-failed"; message: string };

export type FieldEffect = { type: "patch"; value: SettingValue } | null;

export type FieldContext = {
  definition: EditableDefinition;
  /** The value the hub currently reports. Always the fallback authority. */
  storedValue: unknown;
};

export const initialFieldState: FieldState = {
  draft: null,
  custom: { open: false, text: "" },
  confirm: null,
  status: { kind: "idle" },
  validation: null,
};

/** What the control shows: the draft while editing, otherwise stored truth. */
export function effectiveValue(
  state: FieldState,
  context: FieldContext,
): SettingValue | null {
  if (state.draft !== null) return state.draft;
  const stored = context.storedValue;
  if (typeof stored === "number" || typeof stored === "string") return stored;
  return null;
}

function clearedStatus(state: FieldState): FieldStatus {
  // A stale "Saved" beside a control the user has just changed again is a lie
  // in waiting, so editing resets the outcome rather than keeping it around.
  return state.status.kind === "saving" ? state.status : { kind: "idle" };
}

export function fieldReducer(
  state: FieldState,
  event: FieldEvent,
  context: FieldContext,
): { state: FieldState; effect: FieldEffect } {
  const still = (next: Partial<FieldState>): { state: FieldState; effect: FieldEffect } => ({
    state: { ...state, ...next },
    effect: null,
  });

  switch (event.type) {
    case "select": {
      if (event.value === CUSTOM_OPTION) {
        const current = effectiveValue(state, context);
        return still({
          custom: { open: true, text: current === null ? "" : String(current) },
          validation: null,
          status: clearedStatus(state),
        });
      }
      const value: SettingValue =
        context.definition.kind === "number" ? Number(event.value) : event.value;
      return still({
        draft: value,
        custom: { open: false, text: "" },
        validation: null,
        status: clearedStatus(state),
      });
    }

    case "custom-input":
      return still({
        custom: { ...state.custom, text: event.text },
        validation: null,
        status: clearedStatus(state),
      });

    case "submit": {
      let candidate: SettingValue | null;
      if (state.custom.open) {
        if (context.definition.kind !== "number") return still({});
        const parsed = validateNumberDraft(context.definition, state.custom.text);
        if (!parsed.ok) return still({ validation: parsed.message });
        candidate = parsed.value;
      } else {
        candidate = state.draft;
      }
      if (candidate === null) return still({ validation: null });
      if (candidate === context.storedValue) {
        // Submitting the value that is already stored is not a change. Writing
        // it anyway would burn a request and, for retention, could not even be
        // called a reduction — so the control simply settles.
        return still({
          draft: null,
          custom: { open: false, text: "" },
          validation: null,
          status: { kind: "idle" },
        });
      }
      if (
        requiresRetentionConfirmation(
          context.definition.key,
          context.storedValue,
          candidate,
        )
      ) {
        // The dialog comes BEFORE the write. There is no undo afterwards.
        return still({ confirm: { from: context.storedValue as number, nextValue: candidate as number }, validation: null });
      }
      return {
        state: { ...state, validation: null, status: { kind: "saving" } },
        effect: { type: "patch", value: candidate },
      };
    }

    case "confirm": {
      if (!state.confirm) return still({});
      if (state.confirm.from !== context.storedValue) {
        return still({ ...initialFieldState, validation: "The stored period changed. Check it before choosing again." });
      }
      return {
        state: { ...state, confirm: null, status: { kind: "saving" } },
        effect: { type: "patch", value: state.confirm.nextValue },
      };
    }

    case "dismiss-confirm":
      // Cancelling restores the control to the stored value, so the page never
      // shows a number the hub does not hold.
      return still({
        confirm: null,
        draft: null,
        custom: { open: false, text: "" },
        validation: null,
        status: { kind: "idle" },
      });

    case "cancel":
      return still({
        draft: null,
        custom: { open: false, text: "" },
        validation: null,
        status: { kind: "idle" },
        confirm: null,
      });

    case "save-succeeded":
      // The draft is dropped so the control follows the refetched stored value
      // rather than the value the user typed.
      return still({
        draft: null,
        custom: { open: false, text: "" },
        validation: null,
        status: { kind: "saved", warning: event.warning },
      });

    case "save-failed":
      // The draft survives so the user can retry or cancel, but the displayed
      // authority is still whatever the hub reports.
      return still({ status: { kind: "error", message: event.message } });
  }
}
