"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";

// Ancienne adresse du récap. Ses onglets (#plugins, #gestion, #ajout, #breakdance, #themes) sont
// passés dans la rubrique Plugins, qui sait les rouvrir ; sans onglet, on ouvre le tableau de bord.
// Côté client : le fragment (#…) n'est jamais envoyé au serveur.
export default function RecapPage() {
  const router = useRouter();
  useEffect(() => {
    const hash = window.location.hash;
    router.replace(hash.length > 1 ? `/plugins${hash}` : "/");
  }, [router]);
  return null;
}
