import { BellRing, Clock3, NotebookPen, type LucideProps } from "lucide-react";
import type { JournalPresentationIcon } from "./journalTypes";

type JournalIconProps = Omit<LucideProps, "ref"> & {
  name: JournalPresentationIcon;
};

export function JournalIcon({ name: _name, ...props }: JournalIconProps) {
  const Icon = {
    "notebook-pen": NotebookPen,
    "bell-ring": BellRing,
    "clock-3": Clock3,
  }[_name];
  return <Icon {...props} />;
}
