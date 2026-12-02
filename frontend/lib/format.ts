/** Date « YYYY-MM-DD HH:MM:SS » écrite en UTC par le backend, ou null si absente ou illisible. */
export function parseUtc(value: string | null | undefined): Date | null {
  if (!value) return null;
  const date = new Date(value.replace(" ", "T") + "Z");
  return Number.isNaN(date.getTime()) ? null : date;
}

/** « 2 décembre 2026 à 14:05 », dans l'heure locale du navigateur. */
export function formatDateTime(value: string | null | undefined, fallback = "—"): string {
  const date = parseUtc(value);
  return date ? date.toLocaleString("fr-FR", { dateStyle: "long", timeStyle: "short" }) : fallback;
}

/** « il y a 5 min », « il y a 3 h », « hier », sinon la date courte. */
export function formatAgo(value: string | null | undefined, now = Date.now()): string {
  const date = parseUtc(value);
  if (!date) return "—";
  const minutes = Math.round((now - date.getTime()) / 60000);
  if (minutes < 1) return "à l'instant";
  if (minutes < 60) return `il y a ${minutes} min`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `il y a ${hours} h`;
  if (hours < 48) return "hier";
  return date.toLocaleDateString("fr-FR", { day: "numeric", month: "short" });
}

/** « 28 novembre », dans l'heure locale du navigateur (null si la date est absente ou illisible). */
export function formatShortDate(value: string | null | undefined): string | null {
  const date = parseUtc(value);
  return date ? date.toLocaleDateString("fr-FR", { day: "numeric", month: "long" }) : null;
}

/** « 1 site », « 3 sites » ; `many` pour les pluriels irréguliers (« 2 sites lus »). */
export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n > 1 ? many : one}`;
