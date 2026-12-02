"use client";

import axios from "axios";
import { useEffect, useRef, useState } from "react";
import { API_URL } from "./jobs";

/** Progression d'un audit (complet ou de test), telle que renvoyée par /api/progress. */
export type AuditProgress = { status: "idle" | "running" | "done" | "error"; percent: number; label: string };

/**
 * Suivi d'un audit en cours : reprise s'il tourne déjà (autre onglet, rechargement), puis sondage de
 * /progress jusqu'à la fin. `onDone` est appelé à la fin de l'audit, réussi ou non, pour recharger les
 * données ; la barre disparaît 3 s après. Le lancement (POST /scan) reste à l'appelant, qui affiche
 * la progression tout de suite avec `setProgress`. `enabled` à false : aucun appel.
 */
export function useAuditProgress(onDone: () => void, { enabled = true, intervalMs = 2000 } = {}) {
  const [progress, setProgress] = useState<AuditProgress | null>(null);
  const [error, setError] = useState<string | null>(null);
  const running = progress?.status === "running";
  const latestOnDone = useRef(onDone);
  useEffect(() => {
    latestOnDone.current = onDone;
  });

  useEffect(() => {
    if (!enabled) return;
    axios
      .get<AuditProgress>(`${API_URL}/progress`)
      .then(({ data }) => data.status === "running" && setProgress(data))
      .catch(() => {});
  }, [enabled]);

  useEffect(() => {
    if (!enabled || !running) return;
    const interval = setInterval(async () => {
      try {
        const { data } = await axios.get<AuditProgress>(`${API_URL}/progress`);
        if (data.status === "error") {
          setError(data.label);
          setProgress(null);
          latestOnDone.current();
          return;
        }
        setProgress(data);
        if (data.status !== "running") {
          latestOnDone.current();
          setTimeout(() => setProgress(null), 3000);
        }
      } catch {
        /* coupure passagère : on réessaie au prochain tick */
      }
    }, intervalMs);
    return () => clearInterval(interval);
  }, [enabled, running, intervalMs]);

  return { progress, setProgress, running, error, setError };
}
