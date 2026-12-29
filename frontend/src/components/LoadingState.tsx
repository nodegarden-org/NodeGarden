export function LoadingState({ message = "Loading..." }: { message?: string }) {
  return (
    <div className="state-message">
      <p>{message}</p>
    </div>
  );
}
