"use client";

import { useCallback, useState } from "react";
import { PageHeading } from "@/components/layout/AppShell";
import type { Scope } from "@/lib/jobs";
import { useRecap } from "@/lib/recap";
import { INK, MUTED, RED } from "@/lib/ui";
import { useUrlParams } from "@/lib/url";
import { BreakdanceLicenseModal, useBreakdanceInstall } from "./BreakdanceInstall";
import { BreakdanceTab } from "./BreakdanceTab";
import { ManagePluginTab, type Mode } from "./ManagePluginTab";
import { RISK_FILTERS, UpdatePluginsTab, type RiskFilter } from "./UpdatePluginsTab";

type Tab = "mises-a-jour" | "installer" | "activer" | "supprimer" | "licences";

const TABS: { id: Tab; label: string }[] = [
  { id: "mises-a-jour", label: "Mises à jour" },
  { id: "installer", label: "Installer" },
  { id: "activer", label: "Activer / Désactiver" },
  { id: "supprimer", label: "Supprimer" },
  { id: "licences", label: "Licences Breakdance" },
];

const TAB_MODE: Partial<Record<Tab, Mode>> = { installer: "install", activer: "state", supprimer: "delete" };
const MODE_TAB: Record<Mode, Tab> = { install: "installer", state: "activer", delete: "supprimer" };

// Risque dans l'URL sans accent ni majuscule (?risque=eleve).
const RISK_PARAM: Record<RiskFilter, string> = { tous: "", CRITIQUE: "critique", "ÉLEVÉ": "eleve", MOYEN: "moyen", FAIBLE: "faible" };

export function PluginsView({ scope }: { scope: Scope }) {
  // Onglet et filtre de risque dans l'URL : les liens du tableau de bord y mènent directement.
  const { params, setParams } = useUrlParams();
  const rawTab = params.get("onglet");
  const tab: Tab = TABS.some((t) => t.id === rawTab) ? (rawTab as Tab) : "mises-a-jour";
  const risk: RiskFilter = RISK_FILTERS.find((r) => r !== "tous" && RISK_PARAM[r] === params.get("risque")) ?? "tous";

  const [reloadKey, setReloadKey] = useState(0);
  const reload = useCallback(() => setReloadKey((n) => n + 1), []);
  const { data, loading, error } = useRecap(scope, reloadKey);
  // Installation de Breakdance : lancée depuis « Mises à jour » (site en erreur) ou « Licences Breakdance ».
  const bd = useBreakdanceInstall(reload, scope);
  // Job en cours dans Installer / Activer / Supprimer : on ne change pas d'onglet tant qu'il tourne.
  // Suppression lancée depuis une ligne de Mises à jour : même blocage des onglets.
  const [manageBusy, setManageBusy] = useState(false);
  const [inlineDeleteBusy, setInlineDeleteBusy] = useState(false);
  const busy = manageBusy || inlineDeleteBusy;

  // Changer d'onglet oublie le plugin présélectionné par le lien « Supprimer » d'une fiche de site.
  const setTab = useCallback(
    (t: Tab) => setParams({ onglet: t === "mises-a-jour" ? null : t, plugin: null, site: null }),
    [setParams]
  );
  const onModeChange = useCallback((mode: Mode) => setTab(MODE_TAB[mode]), [setTab]);

  const counts: Partial<Record<Tab, number>> = data
    ? {
        "mises-a-jour": data.plugin_frequency.reduce((n, p) => n + p.sites_count, 0),
        licences: data.breakdance_licenses_a_verifier.length,
      }
    : {};
  const mode = TAB_MODE[tab];
  // Lien « Supprimer » de la fiche d'un site : ?plugin=dossier/fichier.php&site=url.
  const preselectPlugin = params.get("plugin");

  return (
    <div className="px-8 py-7">
      <div className="space-y-5">
        <PageHeading
          title="Plugins"
          subtitle={
            scope === "test"
              ? "Mises à jour, installation, activation et suppression sur les sites de l'échantillon."
              : "Mises à jour, installation, activation et suppression sur le parc."
          }
        />

        <nav className="flex flex-wrap gap-6 border-b" style={{ borderColor: "rgba(23,25,28,0.1)" }}>
          {TABS.map((t) => {
            const active = t.id === tab;
            return (
              <button
                key={t.id}
                onClick={() => setTab(t.id)}
                disabled={busy && !active}
                aria-current={active ? "page" : undefined}
                className="-mb-px pb-2.5 pt-1 text-sm cursor-pointer border-b-2 transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
                style={active ? { borderColor: INK, color: INK, fontWeight: 600 } : { borderColor: "transparent", color: MUTED }}
              >
                {t.label}
                {counts[t.id] ? (
                  <span className="ml-1.5 text-xs tabular-nums" style={{ opacity: 0.6 }}>
                    {counts[t.id]}
                  </span>
                ) : null}
              </button>
            );
          })}
        </nav>
        {busy && (
          <p className="text-xs" style={{ color: MUTED }}>
            Une opération est en cours : les autres onglets se débloquent à la fin.
          </p>
        )}

        {loading && !data && <p style={{ color: MUTED }}>Chargement…</p>}
        {error && (
          <div className="flex items-center gap-3">
            <p style={{ color: RED }}>{error}</p>
            <button
              onClick={reload}
              className="px-3 py-1.5 rounded-full text-sm font-medium cursor-pointer"
              style={{ background: "rgba(23,25,28,0.06)", color: INK }}
            >
              Réessayer
            </button>
          </div>
        )}

        {/* Mises à jour et Licences restent montés (masqués) : une mise à jour en cours, les sélections et les
            résultats ✓/✗ survivent à un changement d'onglet. */}
        {data && (
          <>
            <div hidden={tab !== "mises-a-jour"}>
              <UpdatePluginsTab
                plugins={data.plugin_frequency}
                bd={bd}
                risk={risk}
                onRiskChange={(r) => setParams({ risque: r === "tous" ? null : RISK_PARAM[r] })}
                inactiveOnly={params.get("inactifs") === "1"}
                onInactiveOnlyChange={(v) => setParams({ inactifs: v ? "1" : null })}
                scope={scope}
                onChanged={reload}
                onBusyChange={setInlineDeleteBusy}
              />
            </div>
            <div hidden={tab !== "licences"}>
              <BreakdanceTab sites={data.breakdance_licenses_a_verifier} bd={bd} />
            </div>
          </>
        )}
        {mode && (
          <ManagePluginTab
            key={`${mode}:${preselectPlugin ?? ""}`}
            scope={scope}
            reloadKey={reloadKey}
            onChanged={reload}
            mode={mode}
            onModeChange={onModeChange}
            onBusyChange={setManageBusy}
            preselect={preselectPlugin ? { pluginPath: preselectPlugin, url: params.get("site") } : undefined}
          />
        )}
      </div>

      <BreakdanceLicenseModal bd={bd} />
    </div>
  );
}
