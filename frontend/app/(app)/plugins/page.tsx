import Link from "next/link";
import { PageHeading } from "@/components/layout/AppShell";

// Rubrique en construction : les actions plugins sont encore dans les onglets du tableau de bord.
export default function PluginsPage() {
  return (
    <div className="p-8">
      <div className="max-w-7xl mx-auto space-y-6">
        <PageHeading title="Plugins" subtitle="Mises à jour, installation, activation et suppression sur le parc." />
        <p className="text-sm" style={{ color: "#5C636B" }}>
          Cette rubrique arrive bientôt. En attendant, les actions sur les plugins sont dans les onglets du{" "}
          <Link href="/" className="underline font-medium" style={{ color: "var(--color-ink)" }}>
            tableau de bord
          </Link>
          .
        </p>
      </div>
    </div>
  );
}
