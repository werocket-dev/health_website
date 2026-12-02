"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";

// Ancienne adresse du récap. Ses onglets (#plugins, #gestion, #ajout…) sont passés dans la rubrique
// Plugins, et les thèmes dans la page Sites ; sans onglet, on ouvre le tableau de bord.
// Côté client : le fragment (#…) n'est jamais envoyé au serveur.
const LEGACY_HASH: Record<string, string> = {
  plugins: "/plugins",
  breakdance: "/plugins?onglet=licences",
  gestion: "/plugins?onglet=activer",
  suppression: "/plugins?onglet=supprimer",
  ajout: "/plugins?onglet=installer",
  themes: "/sites?filtre=themes-inutilises",
};

export default function RecapPage() {
  const router = useRouter();
  useEffect(() => {
    router.replace(LEGACY_HASH[window.location.hash.slice(1)] ?? "/");
  }, [router]);
  return null;
}
