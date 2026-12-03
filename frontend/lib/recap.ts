"use client";

import type { Scope } from "./jobs";
import { useScopedFetch } from "./scopedFetch";

// Données du récap (/api/recap) : tableau de bord et rubrique Plugins, avec quelques utilitaires d'affichage.

export { API_URL } from "./jobs";

export const mutedText = { color: "rgba(23,25,28,0.5)" };

export type PluginSite = {
  client: string;
  url: string;
  risk: string;
  /** « 11.3.1 → 11.4.0 » (null si l'audit ne l'a pas donnée). */
  versions?: string | null;
  /** État du plugin sur le site, lu par l'agent (null : inconnu, site lu par scraping). */
  is_active?: boolean | null;
  /** dossier/fichier.php du plugin installé, pour proposer sa suppression. */
  plugin_path?: string | null;
};

/** Plugin installé mais désactivé sur un site (l'agent WeRocket n'est jamais listé). */
export type InactivePlugin = { name: string; path: string; version: string | null };

export type PluginFrequency = {
  plugin_slug: string;
  plugin_name: string;
  sites_count: number;
  risk_counts: Record<string, number>;
  sites: PluginSite[];
};

export type PhpObsoleteSite = {
  client: string;
  url: string;
  php_version: string;
};

export type BreakdanceLicenseSite = {
  client: string;
  url: string;
  valid: boolean | null;
  plugin_version: string | null;
};

export type ThemeInfo = {
  slug: string;
  name: string;
  version: string;
  is_active: boolean;
  is_parent_of_active: boolean;
};

/** Thème supprimable : ni le thème actif, ni le parent du thème actif. */
export const isUnusedTheme = (t: ThemeInfo) => !t.is_active && !t.is_parent_of_active;

/** Site avec au moins un thème inutilisé (clé historique : sites_trop_de_themes). */
export type TooManyThemesSite = {
  client: string;
  url: string;
  themes_count: number;
  themes: ThemeInfo[];
};

export type HttpErrorSite = {
  client: string;
  url: string;
  http_status: number;
};

/** Site classé par son pire score IA (sur les 3 captures). */
export type IaSiteScore = {
  client: string;
  url: string;
  scores: Record<string, number>;
  pire_capture: string;
  pire_score: number;
};

/** Santé visuelle : pire des 3 captures, > 70 OK, > 50 à vérifier, sinon à corriger. */
export type IaSante = {
  a_corriger: IaSiteScore[];
  a_verifier: IaSiteScore[];
  ok: number;
  sans_score: number;
  erreur_http: number;
};

export type RecapData = {
  total_sites: number;
  /** Absents du récap de secours PocketBase (aucun audit encore lancé). */
  ia_sante?: IaSante;
  wp_versions?: { client: string; url: string; version: string }[];
  http_erreur: HttpErrorSite[];
  plugin_frequency: PluginFrequency[];
  php_obsolete: PhpObsoleteSite[];
  methode_counts: Record<string, number>;
  breakdance_licenses_a_verifier: BreakdanceLicenseSite[];
  sites_trop_de_themes: TooManyThemesSite[];
  /** Sites ayant des plugins désactivés (absent du récap de secours PocketBase). */
  plugins_inactifs?: { client: string; url: string; plugins: InactivePlugin[] }[];
  last_audit_finished_at: string | null;
};

/** Ajoute ou retire `value` de l'ensemble rangé sous `key` (sélections par plugin ou par site). */
export function toggleIn(prev: Record<string, Set<string>>, key: string, value: string): Record<string, Set<string>> {
  const current = new Set(prev[key] ?? []);
  if (current.has(value)) current.delete(value);
  else current.add(value);
  return { ...prev, [key]: current };
}

/** Sélectionne toutes les `values` sous `key`, ou les désélectionne si elles l'étaient déjà toutes. */
export function toggleAllIn(prev: Record<string, Set<string>>, key: string, values: string[]): Record<string, Set<string>> {
  const current = prev[key] ?? new Set<string>();
  const allSelected = values.every((v) => current.has(v));
  return { ...prev, [key]: new Set(allSelected ? [] : values) };
}

/** Récap du périmètre, rechargé à la demande. Les données précédentes restent affichées pendant le rechargement. */
export function useRecap(scope: Scope, reloadKey: number) {
  return useScopedFetch<RecapData>(
    "/recap",
    scope,
    reloadKey,
    "Impossible de charger le tableau de bord (souvent un souci réseau passager — réessaie dans quelques secondes)."
  );
}
