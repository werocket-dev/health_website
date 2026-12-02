"use client";

import { Suspense } from "react";
import { useScope } from "@/lib/scope";
import { PluginsView } from "./PluginsView";

// Nouvelle clé au changement de périmètre : pas de sélection du parc appliquée à l'échantillon.
export default function PluginsPage() {
  const scope = useScope();
  // Suspense : l'onglet et le filtre de risque sont lus dans l'URL (useSearchParams).
  return (
    <Suspense fallback={null}>
      <PluginsView key={scope} scope={scope} />
    </Suspense>
  );
}
