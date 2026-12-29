type Garden = { id: string; name: string };

const displayKey = (name: string) => name.normalize().trim().replace(/\s+/g, " ").toLowerCase();

/** The fixture IDs are slugs. Prefer a short readable end of the ID,
 * including any uniqueness suffix. Never number gardens by list order. */
export function gardenLabel(garden: Garden, gardens: readonly Garden[]) {
  const key = displayKey(garden.name);
  const peers = gardens.filter(g => g.id !== garden.id && displayKey(g.name) === key);
  if (!peers.length) return garden.name;
  const id = garden.id;
  const end = (id.match(/[^-]+(?:-\d+)?$/)?.[0] ?? id).slice(-10);
  const code = id === end || peers.some(g => g.id.endsWith(end)) ? id : "…" + end;
  return garden.name + " · #" + code;
}
