"use client";

import axios from "axios";
import { useEffect, useState } from "react";
import { API_URL, type Scope } from "./jobs";

/**
 * Charge `path` pour le périmètre affiché, et le recharge quand `reloadKey` change. Pendant un
 * rechargement (ou après une erreur), les données précédentes restent affichées.
 */
export function useScopedFetch<T>(path: string, scope: Scope, reloadKey: number, errorMessage: string) {
  const requestKey = `${scope}:${reloadKey}`;
  const [loaded, setLoaded] = useState<{ key: string; data: T | null; error: string | null }>({ key: "", data: null, error: null });
  useEffect(() => {
    let cancelled = false; // une réponse arrivée après une nouvelle demande est ignorée
    axios
      .get<T>(`${API_URL}${path}`, { params: { scope } })
      .then(({ data }) => {
        if (!cancelled) setLoaded({ key: requestKey, data, error: null });
      })
      .catch(() => {
        if (!cancelled) setLoaded((prev) => ({ key: requestKey, data: prev.data, error: errorMessage }));
      });
    return () => {
      cancelled = true;
    };
  }, [path, requestKey, scope, errorMessage]);
  return { data: loaded.data, loading: loaded.key !== requestKey, error: loaded.error };
}
