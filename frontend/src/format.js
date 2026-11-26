// Dates. The API stores times in UTC ("2026-12-01T09:30:00Z"). A
// datetime-local input shows and returns your own local time with no zone
// ("2026-12-01T10:30"), so convert on the way in and out.

export function toLocalInput(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

export const fromLocalInput = (value) => (value ? new Date(value).toISOString() : null);

export const formatDue = (iso) => new Date(iso).toLocaleString(undefined, {
  weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit",
});

export const isOverdue = (todo) => !todo.done && new Date(todo.due_at) < new Date();

export const hasPin = (todo) => todo.latitude != null && todo.longitude != null;

// When your ban on public pins ends, or null if you're not banned.
export function bannedUntil(me) {
  const until = me?.public_ban_until;
  return until && new Date(until) > new Date() ? until : null;
}

export const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
