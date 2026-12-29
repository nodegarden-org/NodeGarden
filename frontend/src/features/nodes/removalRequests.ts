// Only a mounted detail view can return to Hardware. The view can outlive
// the initiating tab, and either the matching event or a 404 can arrive first.
type Listener = (id: string, registration: string) => void;
const listeners = new Set<Listener>();

export function watchRemoval(id: string, registration: string, onRemoved: () => void) {
  const match: Listener = (removedId, retired) => {
    if (!registration || removedId !== id || retired !== registration) return;
    listeners.delete(match);
    onRemoved();
  };
  listeners.add(match);
  return () => { listeners.delete(match); };
}

export function confirmRemoval(id: string, registration: string) {
  for (const notify of listeners) notify(id, registration);
}
