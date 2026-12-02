"use client";

import { useScope } from "@/lib/scope";
import { DashboardView } from "./_dashboard/DashboardView";

export default function DashboardPage() {
  const scope = useScope();
  // Nouvelle clé au changement de périmètre : rien du parc ne reste affiché dans l'échantillon.
  return <DashboardView key={scope} scope={scope} />;
}
