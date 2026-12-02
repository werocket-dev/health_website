"use client";

import axios from "axios";
import { useEffect, useState } from "react";
import type { Scope } from "./jobs";

/** Opération terminée, telle qu'enregistrée par le backend (data/operations.json). */
export type Operation = {
  kind: string;
  status: "done" | "error";
  scope: Scope | null;
  detail: string | null;
  started_at: string | null;
  finished_at: string;
  total?: number;
  ok?: number;
  errors?: number;
  skipped?: number;
};

export type OperationsState = {
  operations: Operation[];
  /** Dernière lecture réussie des sites du périmètre (relecture des versions ou audit). */
  lastReadAt: string | null;
  /** Heure de la réponse : sert de « maintenant » pour les durées (« il y a 5 min »). */
  at: number;
};

/** Journal des opérations, rechargé quand `reloadKey` change. null tant que rien n'est chargé. */
export function useOperations(scope: Scope, limit: number, reloadKey: unknown = 0): OperationsState | null {
  const [state, setState] = useState<OperationsState | null>(null);
  useEffect(() => {
    let cancelled = false;
    axios
      .get<{ operations: Operation[]; last_read_at: string | null }>("/api/backend/operations", { params: { limit, scope } })
      .then(({ data }) => {
        if (!cancelled) setState({ operations: data.operations, lastReadAt: data.last_read_at, at: Date.now() });
      })
      .catch(() => {
        if (!cancelled) setState((prev) => prev ?? { operations: [], lastReadAt: null, at: Date.now() });
      });
    return () => {
      cancelled = true;
    };
  }, [scope, limit, reloadKey]);
  return state;
}
