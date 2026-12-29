/** NodeGarden Alpha. The standalone appliance embeds the same leaf path. */
export function BrandMark({ className = "ngds-brand__mark" }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" aria-hidden="true" className={className}>
      <path d="M15 27C3 23 3 12 4 5c10 2 15 7 11 22M17 25C16 9 23 4 30 3c0 12-4 20-13 22" />
    </svg>
  );
}

export function Brand() {
  return (
    <>
      <BrandMark />
      <span className="ngds-brand__word">Node<span>Garden</span></span>
    </>
  );
}
