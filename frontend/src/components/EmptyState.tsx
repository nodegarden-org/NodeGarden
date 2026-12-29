import type { ReactNode } from "react";

type Props = {
  message: string;
  action?: ReactNode;
};

export function EmptyState({ message, action }: Props) {
  return (
    <div className="state-message">
      <p>{message}</p>
      {action}
    </div>
  );
}
