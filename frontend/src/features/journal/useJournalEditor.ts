import { createContext, useContext, useLayoutEffect } from "react";
import type { JournalItemDetail, JournalScope } from "../../api/journal";

export type EditorRequest = { date: string; item?: JournalItemDetail; scope?: JournalScope };
export type Result = { message: string; item?: JournalItemDetail };
export type CloseEditor = (result?: Result) => void;

export const JournalEditor = createContext<{
  open: (request: EditorRequest) => void;
  subscribe: (close?: CloseEditor) => () => void;
} | null>(null);

// The receiving page can remount while a draft is open, including on reload.
export function useJournalEditor(close?: CloseEditor) {
  const editor = useContext(JournalEditor);
  useLayoutEffect(() => {
    if (!editor) return;
    return editor.subscribe(close);
  }, [editor, close]);
  if (!editor) throw new Error("Journal editor host missing");
  return editor.open;
}
