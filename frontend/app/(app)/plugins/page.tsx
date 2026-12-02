"use client";

import { useScope } from "@/lib/scope";
import { RecapView } from "../../recap/RecapView";

// Actions sur le parc (mises à jour, thèmes, licences Breakdance, gestion des plugins). La clé
// repart de zéro au changement de périmètre : pas de sélection du parc appliquée à l'échantillon.
export default function PluginsPage() {
  const scope = useScope();
  return (
    <RecapView
      key={scope}
      scope={scope}
      title="Plugins"
      subtitle={
        scope === "test"
          ? "Mises à jour, thèmes, licences et gestion des plugins sur les sites de l'échantillon."
          : "Mises à jour, thèmes, licences et gestion des plugins sur le parc."
      }
    />
  );
}
