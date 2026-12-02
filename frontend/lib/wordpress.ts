"use client";

import { useEffect, useState } from "react";

/** Compare deux versions « 6.8.1 » : négatif si a < b, 0 si égales, positif si a > b. */
export function compareVersions(a: string, b: string): number {
  const pa = a.split(".").map((n) => parseInt(n, 10) || 0);
  const pb = b.split(".").map((n) => parseInt(n, 10) || 0);
  for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
    const diff = (pa[i] ?? 0) - (pb[i] ?? 0);
    if (diff) return diff;
  }
  return 0;
}

/** Vrai si la version installée est connue et plus ancienne que la dernière publiée. */
export function isWordPressOutdated(version: string | null | undefined, latest: string | null): boolean {
  // « N/A (Scraping) » et autres valeurs non numériques : version inconnue, pas ancienne.
  return !!latest && !!version && /^\d+(\.\d+)*$/.test(version) && compareVersions(version, latest) < 0;
}

// Une seule requête à api.wordpress.org par chargement de l'application, partagée par les pages ;
// en cas d'échec, la suivante réessaie.
let latestRequest: Promise<string | null> | null = null;

function fetchLatestWordPress(): Promise<string | null> {
  latestRequest ??= fetch("https://api.wordpress.org/core/version-check/1.7/")
    .then((r) => r.json())
    .then((d) => (d?.offers?.[0]?.version as string | undefined) ?? null)
    .catch(() => {
      latestRequest = null;
      return null;
    });
  return latestRequest;
}

/** Dernière version de WordPress publiée (api.wordpress.org), null tant qu'elle est inconnue. */
export function useLatestWordPress(): string | null {
  const [latest, setLatest] = useState<string | null>(null);
  useEffect(() => {
    let cancelled = false;
    fetchLatestWordPress().then((version) => {
      if (!cancelled) setLatest(version);
    });
    return () => {
      cancelled = true;
    };
  }, []);
  return latest;
}
