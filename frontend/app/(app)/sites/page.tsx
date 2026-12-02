"use client";

import { Suspense } from "react";
import { useScope } from "@/lib/scope";
import { SitesView } from "./SitesView";

export default function SitesPage() {
  const scope = useScope();
  // Suspense : le filtre et la fiche ouverte sont lus dans l'URL (useSearchParams).
  return (
    <Suspense fallback={null}>
      <SitesView key={scope} scope={scope} />
    </Suspense>
  );
}
