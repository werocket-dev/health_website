// Données de la page Sites (/api/sites/overview) et règles de filtre, partagées par le tableau et la fiche.

import { isUnusedTheme, type InactivePlugin, type ThemeInfo } from "@/lib/recap";
import { isWordPressOutdated } from "@/lib/wordpress";

export type Capture = "accueil" | "contact" | "mobile";
export const CAPTURES: Capture[] = ["accueil", "contact", "mobile"];
export const CAPTURE_LABEL: Record<Capture, string> = { accueil: "Accueil", contact: "Contact", mobile: "Mobile" };

export type IaClasse = "a_corriger" | "a_verifier" | "ok" | null;

export type PluginUpdate = {
  slug: string;
  name: string;
  risk: string;
  versions: string | null;
  message: string | null;
  updatable: boolean;
  /** État du plugin sur le site, lu par l'agent (null : inconnu). */
  is_active: boolean | null;
  plugin_path: string | null;
};

export type LicenseInfo = { valid: boolean | null; status?: string; expires?: string; plugin_version?: string };

export type IaVerdict = { verdict: "broken" | "healthy"; decided_at: string; flagged: Capture[] };

export type SiteOverview = {
  client: string;
  url: string;
  http_status: number | null;
  /** Une page affichait encore la maintenance de WordPress après une minute d'attente de l'audit. */
  maintenance_bloquee: boolean;
  ia: { classe: IaClasse; scores: Partial<Record<Capture, number>>; pire_capture: Capture | null; pire_score: number | null };
  /** Captures faites au dernier audit, avec leur score et leur classe (seuils appliqués par le backend). */
  captures: Partial<Record<Capture, { taken_at: string | null; score: number | null; classe: IaClasse }>>;
  verdict: IaVerdict | null;
  wp_version: string | null;
  php_version: string | null;
  php_obsolete: boolean;
  builder: string | null;
  theme: string | null;
  methode: string | null;
  updates_count: number;
  updates: PluginUpdate[];
  maj_critique: boolean;
  licenses: Record<string, LicenseInfo>;
  licence_a_verifier: boolean;
  themes: ThemeInfo[];
  /** Plugins installés mais désactivés (lus par l'agent). */
  inactive_plugins: InactivePlugin[];
  refreshed_at: string | null;
};

export const isHttpError = (s: SiteOverview) => typeof s.http_status === "number" && s.http_status >= 400;

/** Captures sans valeur pour l'IA : page d'erreur ou maintenance WordPress. */
const isCaptureInvalid = (s: SiteOverview) => isHttpError(s) || s.maintenance_bloquee;

export type Filter =
  | "tous"
  | "a-traiter"
  | "ia-a-corriger"
  | "ia-a-verifier"
  | "erreur-http"
  | "licence"
  | "php-obsolete"
  | "wp-a-mettre-a-jour"
  | "themes-inutilises"
  | "plugins-inactifs";

export const FILTERS: { id: Filter; label: string }[] = [
  { id: "tous", label: "Tous" },
  { id: "a-traiter", label: "À traiter" },
  { id: "ia-a-corriger", label: "IA à corriger" },
  { id: "ia-a-verifier", label: "IA à vérifier" },
  { id: "erreur-http", label: "Erreur HTTP / maintenance" },
  { id: "licence", label: "Licence à vérifier" },
  { id: "php-obsolete", label: "PHP obsolète" },
  { id: "wp-a-mettre-a-jour", label: "WordPress à mettre à jour" },
  { id: "themes-inutilises", label: "Thèmes inutilisés" },
  { id: "plugins-inactifs", label: "Plugins inactifs" },
];

/** Au moins un thème ni actif ni parent du thème actif : il se supprime depuis la fiche du site. */
export const hasUnusedThemes = (s: SiteOverview) => s.themes.some(isUnusedTheme);

export const isFilter = (value: string | null): value is Filter => FILTERS.some((f) => f.id === value);

/** Problèmes du site, du plus grave (0) au moins grave : sert au filtre « À traiter » et au tri. */
export function siteIssues(s: SiteOverview, latestWp: string | null): { label: string; level: 0 | 1 | 2 }[] {
  const issues: { label: string; level: 0 | 1 | 2 }[] = [];
  if (s.ia.classe === "a_corriger") issues.push({ label: "IA à corriger", level: 0 });
  if (isHttpError(s)) issues.push({ label: `Erreur HTTP ${s.http_status}`, level: 0 });
  if (s.maintenance_bloquee) issues.push({ label: "Bloqué en maintenance", level: 0 });
  if (s.maj_critique) issues.push({ label: "MAJ critique", level: 0 });
  if (isWordPressOutdated(s.wp_version, latestWp)) issues.push({ label: "WordPress", level: 0 }); // « Urgent », comme au tableau de bord
  if (s.licence_a_verifier) issues.push({ label: "Licence", level: 1 });
  if (s.ia.classe === "a_verifier") issues.push({ label: "IA à vérifier", level: 1 });
  if (s.php_obsolete) issues.push({ label: "PHP obsolète", level: 1 });
  return issues;
}

export function matchesFilter(s: SiteOverview, filter: Filter, latestWp: string | null): boolean {
  switch (filter) {
    case "tous":
      return true;
    case "a-traiter":
      return siteIssues(s, latestWp).length > 0;
    case "ia-a-corriger":
      return s.ia.classe === "a_corriger";
    case "ia-a-verifier":
      return s.ia.classe === "a_verifier";
    case "erreur-http":
      return isCaptureInvalid(s);
    case "licence":
      return s.licence_a_verifier;
    case "php-obsolete":
      return s.php_obsolete;
    case "wp-a-mettre-a-jour":
      return isWordPressOutdated(s.wp_version, latestWp);
    case "themes-inutilises":
      return hasUnusedThemes(s);
    case "plugins-inactifs":
      return s.inactive_plugins.length > 0;
  }
}

/** Tri : les sites les plus touchés d'abord (gravité, nombre de problèmes, pire score IA), puis par nom. */
export function compareSites(a: SiteOverview, b: SiteOverview, latestWp: string | null): number {
  const ia = siteIssues(a, latestWp);
  const ib = siteIssues(b, latestWp);
  const worst = (issues: { level: number }[]) => Math.min(3, ...issues.map((i) => i.level));
  return (
    worst(ia) - worst(ib) ||
    ib.length - ia.length ||
    (a.ia.pire_score ?? 101) - (b.ia.pire_score ?? 101) ||
    a.client.localeCompare(b.client, "fr")
  );
}

export const captureUrl = (s: SiteOverview, capture: Capture, scope: string) =>
  `/api/backend/captures/${capture}?url=${encodeURIComponent(s.url)}&scope=${scope}&v=${encodeURIComponent(s.captures[capture]?.taken_at ?? "")}`;

/** Copie d'une capture rangée par un verdict (« broken/exemple.fr_contact_….png »), via le proxy. */
export const iaLabelUrl = (label: string) => `/api/backend/ia-labels/image/${label.split("/").map(encodeURIComponent).join("/")}`;

export const domainOf = (url: string) => url.replace(/^https?:\/\//, "").replace(/\/$/, "");
