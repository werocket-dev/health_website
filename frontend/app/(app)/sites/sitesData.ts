// Données de la page Sites (/api/sites/overview) et règles de filtre, partagées par le tableau et la fiche.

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
};

export type LicenseInfo = { valid: boolean | null; status?: string; expires?: string; plugin_version?: string };

export type ThemeInfo = { slug: string; name: string; version: string; is_active: boolean; is_parent_of_active: boolean };

export type IaVerdict = { verdict: "broken" | "healthy"; decided_at: string; flagged: Capture[] };

export type SiteOverview = {
  client: string;
  url: string;
  http_status: number | null;
  ia: { classe: IaClasse; scores: Partial<Record<Capture, number>>; pire_capture: Capture | null; pire_score: number | null };
  captures: Partial<Record<Capture, { taken_at: string | null; score: number | null }>>;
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
  refreshed_at: string | null;
};

export const isHttpError = (s: SiteOverview) => typeof s.http_status === "number" && s.http_status >= 400;

/** Seuils du modèle, sur le pire des 3 scores : > 70 OK, > 50 à vérifier, sinon à corriger. */
export const iaColor = (score: number | null | undefined) =>
  score == null ? "#8A9099" : score > 70 ? "#087A61" : score > 50 ? "#B45309" : "#DC2626";

export type Filter =
  | "tous"
  | "a-traiter"
  | "ia-a-corriger"
  | "ia-a-verifier"
  | "erreur-http"
  | "licence"
  | "php-obsolete"
  | "wp-a-mettre-a-jour"
  | "trop-de-themes";

export const FILTERS: { id: Filter; label: string }[] = [
  { id: "tous", label: "Tous" },
  { id: "a-traiter", label: "À traiter" },
  { id: "ia-a-corriger", label: "IA à corriger" },
  { id: "ia-a-verifier", label: "IA à vérifier" },
  { id: "erreur-http", label: "Erreur HTTP" },
  { id: "licence", label: "Licence à vérifier" },
  { id: "php-obsolete", label: "PHP obsolète" },
  { id: "wp-a-mettre-a-jour", label: "WordPress à mettre à jour" },
  { id: "trop-de-themes", label: "Trop de thèmes" },
];

/** Plus de 3 thèmes installés : les inutilisés se suppriment depuis la fiche du site. */
export const hasTooManyThemes = (s: SiteOverview) => s.themes.length > 3;

export const isFilter = (value: string | null): value is Filter => FILTERS.some((f) => f.id === value);

/** Problèmes du site, du plus grave (0) au moins grave : sert au filtre « À traiter » et au tri. */
export function siteIssues(s: SiteOverview, latestWp: string | null): { label: string; level: 0 | 1 | 2 }[] {
  const issues: { label: string; level: 0 | 1 | 2 }[] = [];
  if (s.ia.classe === "a_corriger") issues.push({ label: "IA à corriger", level: 0 });
  if (isHttpError(s)) issues.push({ label: `Erreur HTTP ${s.http_status}`, level: 0 });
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
      return isHttpError(s);
    case "licence":
      return s.licence_a_verifier;
    case "php-obsolete":
      return s.php_obsolete;
    case "wp-a-mettre-a-jour":
      return isWordPressOutdated(s.wp_version, latestWp);
    case "trop-de-themes":
      return hasTooManyThemes(s);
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

export const domainOf = (url: string) => url.replace(/^https?:\/\//, "").replace(/\/$/, "");
