"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback } from "react";

/**
 * Paramètres d'URL d'une page (filtre, onglet, fiche ouverte…) : renvoie leurs valeurs et une fonction
 * pour en changer certains (`null` retire le paramètre). L'adresse est remplacée, pas empilée dans
 * l'historique, et la page ne remonte pas en haut.
 */
export function useUrlParams() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const setParams = useCallback(
    (updates: Record<string, string | null>) => {
      const next = new URLSearchParams(params.toString());
      for (const [key, value] of Object.entries(updates)) {
        if (value === null) next.delete(key);
        else next.set(key, value);
      }
      const query = next.toString();
      router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
    },
    [params, pathname, router]
  );
  return { params, setParams };
}
