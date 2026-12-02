"use client";

import axios from "axios";
import { useEffect, useState } from "react";
import type { Scope } from "./jobs";

// Données du récap (/api/recap) : tableau de bord et rubrique Plugins, avec quelques utilitaires d'affichage.

export const API_URL = "/api/backend";

export const mutedText = { color: "rgba(23,25,28,0.5)" };

export type IAFaibleSite = {
  client: string;
  url: string;
  scores: Record<string, number>;
};

export type PluginSite = {
  client: string;
  url: string;
  risk: string;
};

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
  maj_critiques?: number;
  updates_pending?: number;
  wp_versions?: { client: string; url: string; version: string }[];
  ia_faible: IAFaibleSite[];
  http_erreur: HttpErrorSite[];
  plugin_frequency: PluginFrequency[];
  php_obsolete: PhpObsoleteSite[];
  methode_counts: Record<string, number>;
  breakdance_licenses_a_verifier: BreakdanceLicenseSite[];
  sites_trop_de_themes: TooManyThemesSite[];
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
  const requestKey = `${scope}:${reloadKey}`;
  const [loaded, setLoaded] = useState<{ key: string; data: RecapData | null; error: string | null }>({
    key: "",
    data: null,
    error: null,
  });
  useEffect(() => {
    let cancelled = false;
    axios
      .get<RecapData>(`${API_URL}/recap`, { params: { scope } })
      .then(({ data }) => {
        if (!cancelled) setLoaded({ key: requestKey, data, error: null });
      })
      .catch(() => {
        if (cancelled) return;
        setLoaded((prev) => ({
          key: requestKey,
          data: prev.data,
          error: "Impossible de charger le tableau de bord (souvent un souci réseau passager — réessaie dans quelques secondes).",
        }));
      });
    return () => {
      cancelled = true;
    };
  }, [requestKey, scope]);
  return { data: loaded.data, loading: loaded.key !== requestKey, error: loaded.error };
}
