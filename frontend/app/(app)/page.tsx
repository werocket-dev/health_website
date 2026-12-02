"use client";

import { useScope } from "@/lib/scope";
import { RecapView } from "../recap/RecapView";
import { TestView } from "../test/TestView";

// Tableau de bord : le récap du périmètre choisi dans la barre latérale.
// En mode Test, les contrôles de l'échantillon (tirage, audit court) s'affichent au-dessus.
export default function DashboardPage() {
  const scope = useScope();
  return scope === "test" ? <TestView /> : <RecapView scope="parc" />;
}
