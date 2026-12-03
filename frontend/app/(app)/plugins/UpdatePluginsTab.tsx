"use client";

import axios from "axios";
import { useEffect, useMemo, useState } from "react";
import { Card } from "@/components/ui/Card";
import { errorDetail, useSiteJob, type Scope } from "@/lib/jobs";
import { DANGER_OUTLINE, GREEN, RED } from "@/lib/ui";
import { BREAKDANCE_STATUS_LABEL, breakdanceJobColor, type BreakdanceInstall } from "./BreakdanceInstall";
import { confirmPluginDeletion } from "./ManagePluginTab";
import { API_URL, mutedText, toggleAllIn, toggleIn, type PluginFrequency } from "@/lib/recap";

const MAX_CONSECUTIVE_FAILURES = 5;

const RISK_LABELS: Record<string, string> = {
  CRITIQUE: "Critique",
  ÉLEVÉ: "Élevé",
  MOYEN: "Moyen",
  FAIBLE: "Faible",
  INCONNU: "Inconnu",
  AUCUN: "Aucun",
};

function riskColor(risk: string): { bg: string; color: string } {
  switch (risk) {
    case "CRITIQUE":
      return { bg: "rgba(220,38,38,0.1)", color: RED };
    case "ÉLEVÉ":
      return { bg: "rgba(234,88,12,0.1)", color: "#ea580c" };
    case "MOYEN":
      return { bg: "rgba(217,119,6,0.1)", color: "#d97706" };
    case "FAIBLE":
      return { bg: "rgba(0,226,138,0.12)", color: GREEN };
    default:
      return { bg: "rgba(23,25,28,0.06)", color: "rgba(23,25,28,0.55)" };
  }
}

type UpdateState = "loading" | "success" | "error";

/** Filtres de risque proposés au-dessus de la liste (« tous » : pas de filtre). */
export const RISK_FILTERS = ["tous", "CRITIQUE", "ÉLEVÉ", "MOYEN", "FAIBLE"] as const;
export type RiskFilter = (typeof RISK_FILTERS)[number];

/** Ajoute ou retire `value` d'un ensemble (copie : état React). */
function toggleSet(prev: Set<string>, value: string): Set<string> {
  const next = new Set(prev);
  if (next.has(value)) next.delete(value);
  else next.add(value);
  return next;
}

/** Où en est la suppression d'un site : en cours, faite, ou en échec (erreur ou site ignoré par le garde-fou). */
function deleteOutcome(state: { status: string } | undefined): "running" | "done" | "failed" {
  if (state?.status === "done") return "done";
  if (state?.status === "error" || state?.status === "skipped") return "failed";
  return "running";
}

/** Ne garde, pour chaque plugin, que les sites qui passent `keep` ; les plugins sans site disparaissent. */
function keepSites(plugins: PluginFrequency[], keep: (site: PluginFrequency["sites"][number]) => boolean): PluginFrequency[] {
  return plugins.flatMap((p) => {
    const sites = p.sites.filter(keep);
    if (sites.length === 0) return [];
    const risk_counts = sites.reduce<Record<string, number>>((acc, s) => ({ ...acc, [s.risk]: (acc[s.risk] ?? 0) + 1 }), {});
    return [{ ...p, sites, sites_count: sites.length, risk_counts }];
  });
}

/** Plugins à mettre à jour, par fréquence : mise à jour site par site via l'agent. */
export function UpdatePluginsTab({
  plugins: allPlugins,
  bd,
  risk,
  onRiskChange,
  inactiveOnly,
  onInactiveOnlyChange,
  scope,
  onChanged,
  onBusyChange,
}: {
  plugins: PluginFrequency[];
  bd: BreakdanceInstall;
  risk: RiskFilter;
  onRiskChange: (risk: RiskFilter) => void;
  /** Seulement les sites où le plugin est inactif (lien « Alerte sécurité » du tableau de bord). */
  inactiveOnly: boolean;
  onInactiveOnlyChange: (inactiveOnly: boolean) => void;
  scope: Scope;
  /** Recharge le récap (après une suppression : la ligne disparaît). */
  onChanged: () => void;
  /** Prévenu quand une suppression lancée d'ici démarre ou se termine : la page bloque alors ses onglets. */
  onBusyChange: (busy: boolean) => void;
}) {
  const byRisk = useMemo(() => (risk === "tous" ? allPlugins : keepSites(allPlugins, (s) => s.risk === risk)), [allPlugins, risk]);
  const plugins = useMemo(() => (inactiveOnly ? keepSites(byRisk, (s) => s.is_active === false) : byRisk), [byRisk, inactiveOnly]);
  // Mises à jour sur un plugin inactif, au niveau de risque choisi (pastille « Inactifs »).
  const inactiveCount = useMemo(
    () => byRisk.reduce((n, p) => n + p.sites.filter((s) => s.is_active === false).length, 0),
    [byRisk]
  );
  // Nombre de mises à jour (plugin × site) par niveau de risque, pour les pastilles.
  const riskCounts = useMemo(() => {
    const counts: Record<string, number> = { tous: 0 };
    for (const p of allPlugins) {
      for (const s of p.sites) {
        counts.tous += 1;
        counts[s.risk] = (counts[s.risk] ?? 0) + 1;
      }
    }
    return counts;
  }, [allPlugins]);
  // Suppression d'un plugin inactif directement depuis sa ligne (même job que l'onglet Supprimer).
  const [deleting, setDeleting] = useState<{ path: string; name: string; url: string; client: string } | null>(null);
  const deleteJob = useSiteJob<{ status: string; message?: string }, "delete">({
    kinds: [], // pas de reprise à l'ouverture : l'onglet Supprimer reprend les jobs de suppression
    noun: () => "la suppression",
    onFinished: onChanged,
  });
  useEffect(() => {
    onBusyChange(deleteJob.running);
  }, [deleteJob.running, onBusyChange]);
  const deleteSite = (p: PluginFrequency, site: PluginFrequency["sites"][number]) => {
    if (!site.plugin_path || deleteJob.running) return;
    if (!confirmPluginDeletion(p.plugin_name, site.client)) return;
    setDeleting({ path: site.plugin_path, name: p.plugin_name, url: site.url, client: site.client });
    void deleteJob.start("delete", "/plugins/delete", { plugin_path: site.plugin_path, urls: [site.url], scope }, [site.url]);
  };
  const deleteState = deleting ? deleteJob.sites?.[deleting.url] : undefined;

  const [query, setQuery] = useState("");
  const [expanded, setExpanded] = useState<string | null>(null);
  // Filtre « Inactifs » : tout est déplié d'office, on peut replier plugin par plugin.
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  // Sites cochés, par plugin.
  const [selected, setSelected] = useState<Record<string, Set<string>>>({});
  const [updateState, setUpdateState] = useState<Record<string, UpdateState>>({});
  // Message du serveur par site et plugin : raison d'un échec (licence refusée, agent injoignable…), ou
  // « Déjà à jour (x.y) » quand le plugin l'était déjà.
  const [updateMessages, setUpdateMessages] = useState<Record<string, string>>({});
  const [notice, setNotice] = useState<string | null>(null);

  // Sans recherche : les 15 plugins les plus fréquents. Avec : tous ceux qui correspondent
  // (par nom de plugin, ou par site — alors seuls les sites correspondants sont listés).
  const view = useMemo(() => {
    const q = query.trim().toLowerCase();
    // Sans recherche ni filtre : les 15 plus fréquents ; avec un filtre (risque, inactifs), tous ceux qui restent.
    if (!q) return risk === "tous" && !inactiveOnly ? plugins.slice(0, 15) : plugins;
    return plugins.flatMap((p) =>
      p.plugin_name.toLowerCase().includes(q) || p.plugin_slug.toLowerCase().includes(q)
        ? [p]
        : keepSites([p], (s) => s.client.toLowerCase().includes(q) || s.url.toLowerCase().includes(q))
    );
  }, [plugins, query, risk, inactiveOnly]);

  /** `shown` : sites affichés pour ce plugin. Un site coché puis masqué (filtre de risque, recherche)
   *  n'est jamais mis à jour sans qu'on le voie. */
  const handleBulkUpdate = async (pluginSlug: string, shown: string[]) => {
    const chosen = selected[pluginSlug] ?? new Set<string>();
    const urls = shown.filter((u) => chosen.has(u));
    if (urls.length === 0) return;
    setNotice(null);

    // Garde-fou : une série d'échecs d'affilée signale un blocage (pare-feu, IP
    // bannie, agent trop ancien). Insister multiplie les requêtes en erreur, ce qui
    // peut faire bannir l'IP — on arrête et on le dit.
    let consecutiveFailures = 0;
    for (const url of urls) {
      if (consecutiveFailures >= MAX_CONSECUTIVE_FAILURES) {
        setNotice(
          `Mise à jour arrêtée après ${MAX_CONSECUTIVE_FAILURES} échecs consécutifs : ${urls.length - urls.indexOf(url)} site(s) non traité(s). Vérifie les erreurs avant de relancer.`
        );
        break;
      }
      const key = `${url}::${pluginSlug}`;
      setUpdateState((prev) => ({ ...prev, [key]: "loading" }));
      // Nouvel essai : le message du précédent (erreur ou « Déjà à jour ») ne vaut plus.
      setUpdateMessages((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
      try {
        const { data } = await axios.post<{ message?: string; already_up_to_date?: boolean }>(`${API_URL}/update-plugin`, {
          url,
          plugin_slug: pluginSlug,
        });
        setUpdateState((prev) => ({ ...prev, [key]: "success" }));
        // « Déjà à jour (3.8.0) » : le plugin l'était avant le clic (lecture périmée), on le dit.
        if (data?.already_up_to_date && data.message) setUpdateMessages((prev) => ({ ...prev, [key]: data.message as string }));
        consecutiveFailures = 0;
      } catch (e) {
        setUpdateState((prev) => ({ ...prev, [key]: "error" }));
        setUpdateMessages((prev) => ({ ...prev, [key]: errorDetail(e, "Échec de la mise à jour") }));
        consecutiveFailures += 1;
      }
    }
  };

  const bdEntries = Object.entries(bd.sites);
  const bdRunning = bd.job.running;

  return (
    <Card title="Plugins nécessitant une mise à jour, par fréquence">
      <div className="flex flex-wrap gap-2 mb-4">
        {RISK_FILTERS.map((r) => {
          const active = r === risk;
          const { color } = riskColor(r);
          const count = riskCounts[r] ?? 0;
          return (
            <button
              key={r}
              onClick={() => onRiskChange(r)}
              className="flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-medium cursor-pointer border transition-colors"
              style={
                active
                  ? { background: "var(--color-ink)", color: "#FFFFFF", borderColor: "transparent" }
                  : { background: "#FFFFFF", color: count ? "var(--color-ink)" : "#9AA0A6", borderColor: "rgba(23,25,28,0.1)" }
              }
            >
              {r !== "tous" && <span className="w-1.5 h-1.5 rounded-full" style={{ background: color }} />}
              {r === "tous" ? "Tous" : RISK_LABELS[r]}
              <span className="tabular-nums" style={{ opacity: 0.6 }}>
                {count}
              </span>
            </button>
          );
        })}
        <span className="w-px self-stretch mx-1" style={{ background: "rgba(23,25,28,0.12)" }} />
        <button
          onClick={() => onInactiveOnlyChange(!inactiveOnly)}
          title="Plugins installés mais désactivés : souvent inutiles, mieux vaut les supprimer que les mettre à jour"
          className="flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-medium cursor-pointer border transition-colors"
          style={
            inactiveOnly
              ? { background: "var(--color-ink)", color: "#FFFFFF", borderColor: "transparent" }
              : { background: "#FFFFFF", color: inactiveCount ? "var(--color-ink)" : "#9AA0A6", borderColor: "rgba(23,25,28,0.1)" }
          }
        >
          {inactiveOnly ? "✓ " : ""}Inactifs
          <span className="tabular-nums" style={{ opacity: 0.6 }}>
            {inactiveCount}
          </span>
        </button>
      </div>
      {/* Bilan de la dernière suppression : la ligne disparaît une fois le récap rechargé. */}
      {(deleteJob.error || (deleting && deleteJob.finished)) && (
        <p
          className="mb-4 text-xs"
          style={{ color: deleteJob.error || deleteOutcome(deleteState) !== "done" ? RED : GREEN }}
        >
          {deleteJob.error
            ? deleteJob.error
            : deleteOutcome(deleteState) === "done"
              ? `✓ ${deleting?.name} supprimé de ${deleting?.client}.`
              : `✗ ${deleting?.name} n'a pas pu être supprimé de ${deleting?.client}${deleteState?.message ? ` : ${deleteState.message}` : "."}`}
        </p>
      )}
      {(bdRunning || bd.job.error || bdEntries.length > 0) && (
        <div className="mb-4 rounded-lg p-3 space-y-1" style={{ background: "rgba(23,25,28,0.03)" }}>
          <p className="text-xs font-medium" style={{ color: "var(--color-ink)" }}>
            Installation de Breakdance{bdRunning ? " en cours…" : " terminée"}
          </p>
          {bd.job.error && (
            <p className="text-xs" style={{ color: RED }}>
              {bd.job.error}
            </p>
          )}
          {bd.job.abortReason && (
            <p className="text-xs" style={{ color: "#b45309" }}>
              Job arrêté : {bd.job.abortReason}
            </p>
          )}
          {bdEntries.map(([url, job]) => (
            <div key={url} className="flex items-start gap-3 text-xs">
              <span className="flex-1" style={{ color: "var(--color-ink)" }}>
                {url.replace(/^https?:\/\//, "")}
              </span>
              <span className="text-right" style={{ color: breakdanceJobColor(job) }}>
                {BREAKDANCE_STATUS_LABEL[job.status]}
                {job.status === "error" && job.message ? ` — ${job.message}` : ""}
              </span>
            </div>
          ))}
        </div>
      )}
      <input
        type="search"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        placeholder="Rechercher un plugin ou un site (nom, URL)…"
        className="w-full mb-4 px-3 py-2 rounded-lg border text-sm"
        style={{ borderColor: "rgba(23,25,28,0.15)", color: "var(--color-ink)" }}
      />
      {view.length === 0 && (
        <p className="text-sm" style={mutedText}>
          {query.trim()
            ? "Aucun plugin ni site ne correspond à cette recherche."
            : risk !== "tous" || inactiveOnly
              ? "Aucune mise à jour pour ces filtres."
              : "Aucun plugin à mettre à jour."}
        </p>
      )}
      <div className="space-y-1.5">
        {view.map((p) => {
          // Filtre « Inactifs » : peu de lignes, toutes dépliées pour voir directement les sites concernés.
          const isExpanded = inactiveOnly ? !collapsed.has(p.plugin_slug) : expanded === p.plugin_slug;
          const sel = selected[p.plugin_slug] ?? new Set<string>();
          const urls = p.sites.map((s) => s.url);
          const allSelected = urls.length > 0 && urls.every((u) => sel.has(u));
          const selectedShown = urls.filter((u) => sel.has(u)).length;

          return (
            <div key={p.plugin_slug} className="rounded overflow-hidden" style={{ background: "rgba(23,25,28,0.02)" }}>
              <button
                onClick={() =>
                  inactiveOnly
                    ? setCollapsed((prev) => toggleSet(prev, p.plugin_slug))
                    : setExpanded(isExpanded ? null : p.plugin_slug)
                }
                className="w-full flex items-center justify-between text-sm py-1.5 px-3 cursor-pointer"
              >
                <span className="font-medium" style={{ color: "var(--color-ink)" }}>
                  {p.plugin_name}
                </span>
                <div className="flex items-center gap-2">
                  {Object.entries(p.risk_counts).map(([risk, count]) => {
                    const { bg, color } = riskColor(risk);
                    return (
                      <span key={risk} className="px-2 py-0.5 rounded-full text-xs font-medium" style={{ background: bg, color }}>
                        {RISK_LABELS[risk] ?? risk} × {count}
                      </span>
                    );
                  })}
                  <span
                    className="px-2 py-0.5 rounded-full text-xs font-semibold"
                    style={{ background: "rgba(23,25,28,0.08)", color: "var(--color-ink)" }}
                  >
                    {p.sites_count} site{p.sites_count > 1 ? "s" : ""}
                  </span>
                  <span style={{ color: "rgba(23,25,28,0.4)" }}>{isExpanded ? "▲" : "▼"}</span>
                </div>
              </button>

              {isExpanded && (
                <div className="px-3 pb-3 space-y-1">
                  <div className="flex items-center justify-between py-1.5">
                    <button
                      onClick={() => setSelected((prev) => toggleAllIn(prev, p.plugin_slug, urls))}
                      className="text-xs font-medium cursor-pointer hover:underline"
                      style={{ color: "var(--color-deep-teal)" }}
                    >
                      {allSelected ? "Tout désélectionner" : "Tout sélectionner"}
                    </button>
                    {notice && (
                      <span className="text-xs mr-3" style={{ color: "#b45309" }}>
                        {notice}
                      </span>
                    )}
                    <button
                      onClick={() => handleBulkUpdate(p.plugin_slug, urls)}
                      disabled={selectedShown === 0}
                      className="px-3 py-1 rounded-full text-xs font-medium cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                      style={{ background: "var(--color-neon)", color: "var(--color-ink)" }}
                    >
                      Mettre à jour la sélection ({selectedShown})
                    </button>
                  </div>
                  {p.sites.map((site) => {
                    const status = updateState[`${site.url}::${p.plugin_slug}`];
                    const message = updateMessages[`${site.url}::${p.plugin_slug}`];
                    const bdJob = bd.sites[site.url];
                    const { color } = riskColor(site.risk);
                    return (
                      <label
                        key={site.url}
                        className="flex items-center gap-2 text-xs py-1 px-2 rounded cursor-pointer"
                        style={{ background: "rgba(255,255,255,0.6)" }}
                      >
                        <input
                          type="checkbox"
                          checked={sel.has(site.url)}
                          onChange={() => setSelected((prev) => toggleIn(prev, p.plugin_slug, site.url))}
                        />
                        <span className="flex-1 min-w-0 truncate" style={{ color: "var(--color-ink)" }}>
                          {site.client}
                        </span>
                        {site.versions && (
                          <span className="tabular-nums whitespace-nowrap" style={mutedText}>
                            {site.versions}
                          </span>
                        )}
                        {/* Inactif : ses fichiers restent sur le serveur (une faille peut s'exploiter quand même) ;
                            s'il ne sert pas, mieux vaut le supprimer que le mettre à jour. */}
                        {site.is_active === false && (
                          <>
                            <span
                              className="px-1.5 py-0.5 rounded text-[11px] font-medium"
                              style={{ background: "rgba(23,25,28,0.06)", color: "rgba(23,25,28,0.6)" }}
                              title="Plugin installé mais désactivé sur ce site"
                            >
                              inactif
                            </span>
                            {site.plugin_path &&
                              (deleting?.url === site.url && deleting.path === site.plugin_path && deleteState ? (
                                <span
                                  className="whitespace-nowrap"
                                  style={{ color: deleteOutcome(deleteState) === "failed" ? RED : "rgba(23,25,28,0.5)" }}
                                >
                                  {{ done: "✓ Supprimé", failed: `✗ ${deleteState.message ?? "Échec de la suppression"}`, running: "Suppression…" }[
                                    deleteOutcome(deleteState)
                                  ]}
                                </span>
                              ) : (
                                <button
                                  onClick={(e) => {
                                    e.preventDefault(); // dans un <label> : ne pas cocher la case
                                    deleteSite(p, site);
                                  }}
                                  disabled={deleteJob.running}
                                  className="whitespace-nowrap px-2 py-0.5 rounded border text-[11px] font-semibold cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                                  style={DANGER_OUTLINE}
                                  title="Un plugin inactif ne sert à rien sur le site : le supprimer retire aussi la faille"
                                >
                                  Supprimer
                                </button>
                              ))}
                          </>
                        )}
                        <span className="whitespace-nowrap" style={{ color }}>{RISK_LABELS[site.risk] ?? site.risk}</span>
                        {status && (
                          <span
                            className="max-w-[45%] truncate"
                            title={message}
                            style={{
                              color: status === "success" ? GREEN : status === "error" ? RED : "rgba(23,25,28,0.5)",
                            }}
                          >
                            {status === "loading"
                              ? "..."
                              : status === "success"
                                ? `✓ ${message ?? "OK"}`
                                : `✗ Erreur${message ? ` — ${message}` : ""}`}
                          </span>
                        )}
                        {p.plugin_slug === "breakdance" && bdJob && (
                          <span title={bdJob.message} style={{ color: breakdanceJobColor(bdJob) }}>
                            {BREAKDANCE_STATUS_LABEL[bdJob.status]}
                            {bdJob.status === "error" && bdJob.message ? ` — ${bdJob.message}` : ""}
                          </span>
                        )}
                        {/* Mise à jour Breakdance refusée (licence) : on propose de réinstaller depuis le zip. */}
                        {status === "error" && p.plugin_slug === "breakdance" && (
                          <button
                            onClick={(e) => {
                              e.preventDefault();
                              bd.setTargets(new Set([site.url]));
                              bd.setShowModal(true);
                            }}
                            disabled={bdRunning}
                            className="px-2 py-0.5 rounded-full text-xs font-medium cursor-pointer disabled:opacity-60 disabled:cursor-not-allowed"
                            style={{ background: "var(--color-ink)", color: "var(--color-white)" }}
                          >
                            {bdRunning ? "Installation en cours…" : "Installer la nouvelle version"}
                          </button>
                        )}
                      </label>
                    );
                  })}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </Card>
  );
}
