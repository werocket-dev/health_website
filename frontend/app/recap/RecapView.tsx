"use client";

import axios from "axios";
import { useEffect, useState, type ReactNode } from "react";
import { PageHeader } from "@/components/layout/PageHeader";
import { LogoutButton } from "@/components/layout/LogoutButton";
import { errorDetail, pollJob, useJobSignal, useResumeJob, type Scope } from "@/lib/jobs";
import { BreakdanceLicenseModal, useBreakdanceInstall } from "./BreakdanceInstall";
import { BreakdanceTab } from "./BreakdanceTab";
import { ManagePluginTab } from "./ManagePluginTab";
import { ProblemsTab, type ProblemTab } from "./ProblemsTab";
import { API_URL, type RecapData } from "./recapData";
import { ThemesTab } from "./ThemesTab";
import { UpdatePluginsTab } from "./UpdatePluginsTab";

function formatLastAudit(finishedAt: string | null): string {
  if (!finishedAt) return "aucun audit pour l'instant";
  // "YYYY-MM-DD HH:MM:SS" écrit en UTC côté backend — on le parse comme tel
  // pour afficher l'heure locale du navigateur, pas l'heure serveur brute.
  const date = new Date(finishedAt.replace(" ", "T") + "Z");
  if (Number.isNaN(date.getTime())) return "aucun audit pour l'instant";
  return date.toLocaleString("fr-FR", { dateStyle: "long", timeStyle: "short" });
}

type RecapTab = "problemes" | "plugins" | "themes" | "breakdance" | "gestion";
const RECAP_TABS: RecapTab[] = ["problemes", "plugins", "themes", "breakdance", "gestion"];

function StatTile({
  label,
  value,
  hint,
  alert,
  onClick,
}: {
  label: string;
  value: string;
  hint: string;
  alert?: boolean;
  onClick?: () => void;
}) {
  const content = (
    <>
      <p className="text-xs font-semibold uppercase tracking-wide" style={{ color: "rgba(23,25,28,0.5)" }}>
        {label}
      </p>
      <p className="text-3xl font-semibold mt-1" style={{ color: alert ? "#b45309" : "var(--color-ink)" }}>
        {value}
      </p>
      <p className="text-xs mt-1" style={{ color: "rgba(23,25,28,0.5)" }}>
        {hint}
      </p>
    </>
  );
  const style = {
    borderColor: "rgba(23,25,28,0.08)",
    background: "var(--color-white)",
    boxShadow: "0 16px 40px -30px rgba(0,0,0,0.35)",
  };
  const className = "rounded-2xl border p-5 text-left";
  return onClick ? (
    <button onClick={onClick} className={`${className} cursor-pointer hover:shadow-md transition-shadow`} style={style}>
      {content}
    </button>
  ) : (
    <div className={className} style={style}>
      {content}
    </div>
  );
}

export type RecapScope = Scope;

// scope « test » : l'échantillon de l'onglet Test (mêmes onglets et mêmes actions que le parc).
// topSlot s'affiche au-dessus du récap ; reloadKey force un rechargement des données.
export function RecapView({
  scope,
  topSlot,
  reloadKey = 0,
}: {
  scope: RecapScope;
  topSlot?: ReactNode;
  reloadKey?: number;
}) {
  const [data, setData] = useState<RecapData | null>(null);
  const [retryCount, setRetryCount] = useState(0);
  // Chargement en cours tant que la dernière réponse reçue ne correspond pas à la demande actuelle
  // (périmètre, rechargement demandé par la page ou par un onglet). Les données précédentes restent affichées.
  const requestKey = `${scope}:${reloadKey}:${retryCount}`;
  const [loaded, setLoaded] = useState<{ key: string; error: string | null }>({ key: "", error: null });
  const loading = loaded.key !== requestKey;
  const error = loading ? null : loaded.error;
  const [tab, setTab] = useState<RecapTab>("problemes");
  const [problemTab, setProblemTab] = useState<ProblemTab>("erreur");
  // « Ajouter un plugin » est devenu le mode Installer de « Gérer un plugin » : #ajout y mène toujours.
  const [manageMode, setManageMode] = useState<"install" | undefined>(undefined);
  const reload = () => setRetryCount((n) => n + 1);

  // L'onglet est dans l'URL (#plugins…) : un lien ou un rechargement retombe sur le bon onglet.
  useEffect(() => {
    const raw = window.location.hash.slice(1);
    // Anciens onglets : #suppression et #ajout mènent à « Gérer un plugin » (#ajout en mode Installer).
    const hash = (raw === "suppression" || raw === "ajout" ? "gestion" : raw) as RecapTab;
    // Lu après le montage (pas dans useState) : le rendu serveur n'a pas d'URL avec #.
    /* eslint-disable react-hooks/set-state-in-effect */
    if (raw === "ajout") setManageMode("install");
    if (RECAP_TABS.includes(hash)) setTab(hash);
    /* eslint-enable react-hooks/set-state-in-effect */
  }, []);

  const goTab = (next: RecapTab, sub?: ProblemTab) => {
    setTab(next);
    setManageMode(undefined); // #ajout ne vaut que pour l'ouverture de la page
    if (sub) setProblemTab(sub);
    window.history.replaceState(null, "", `#${next}`);
  };

  const problemCount = data ? data.http_erreur.length + data.ia_faible.length + data.php_obsolete.length : 0;

  // Installation Breakdance : lancée depuis « Mettre à jour » ou « Licences Breakdance », suivie dans les deux.
  const bd = useBreakdanceInstall(reload);

  // Actualise tout sauf l'IA (plugins, MAJ, thèmes, licences, versions) en relisant chaque site.
  const [refresh, setRefresh] = useState<{ done: number; total: number; running: boolean; error: string | null } | null>(null);

  const handleRefresh = async () => {
    setRefresh({ done: 0, total: 0, running: true, error: null });
    try {
      const { data: started } = await axios.post<{ job_id: string }>(`${API_URL}/plugins/refresh`, { scope });
      await followRefresh(started.job_id);
    } catch (e) {
      setRefresh({ done: 0, total: 0, running: false, error: errorDetail(e, "Échec de l'actualisation") });
    }
  };

  // Le job tourne sur le serveur : on reprend son suivi après un changement de page ou un rechargement.
  const followRefresh = async (jobId: string, resumed = false) => {
    setRefresh((prev) => prev ?? { done: 0, total: 0, running: true, error: null });
    try {
      const done = await pollJob<{ finished: boolean; sites: Record<string, { status: string }> }>(
        `/plugins/jobs/${jobId}`,
        (status) => {
          const all = Object.values(status.sites);
          setRefresh({
            done: all.filter((j) => ["done", "error", "skipped"].includes(j.status)).length,
            total: all.length,
            running: !status.finished,
            error: null,
          });
        },
        { signal: getSignal(), firstDelay: resumed ? 0 : 3000 }
      );
      if (done) reload(); // recharge le récap avec les données relues
    } catch (e) {
      setRefresh({ done: 0, total: 0, running: false, error: errorDetail(e, "Suivi de l'actualisation interrompu") });
    }
  };

  const getSignal = useJobSignal();
  useResumeJob(["refresh"], (jobId) => void followRefresh(jobId, true));

  useEffect(() => {
    let cancelled = false; // une réponse arrivée après une nouvelle demande est ignorée
    axios
      .get<RecapData>(`${API_URL}/recap`, { params: { scope } })
      .then(({ data }) => {
        if (cancelled) return;
        // Un backend plus ancien peut ne pas renvoyer toutes les listes : on les complète
        // plutôt que de faire planter la page.
        setData({
          ...data,
          ia_faible: data.ia_faible ?? [],
          http_erreur: data.http_erreur ?? [],
          plugin_frequency: data.plugin_frequency ?? [],
          php_obsolete: data.php_obsolete ?? [],
          methode_counts: data.methode_counts ?? {},
          breakdance_licenses_a_verifier: data.breakdance_licenses_a_verifier ?? [],
          sites_trop_de_themes: data.sites_trop_de_themes ?? [],
        });
        setLoaded({ key: requestKey, error: null });
      })
      .catch(() => {
        if (cancelled) return;
        setLoaded({
          key: requestKey,
          error: "Impossible de charger le récap (souvent un souci réseau passager vers PocketBase — réessaie dans quelques secondes).",
        });
      });
    return () => {
      cancelled = true;
    };
  }, [requestKey, scope]);

  return (
    <div className="flex flex-col h-screen">
      <PageHeader
        title={scope === "test" ? "Test — audits courts" : "Récap du parc"}
        nav={[
          { label: "Résultats", href: "/" },
          { label: "Récap", href: "/recap" },
          { label: "Test", href: "/test" },
        ]}
        actions={<LogoutButton />}
      />

      <div
        className="flex-1 p-8 overflow-y-auto"
        style={{
          background: "linear-gradient(130deg, var(--color-chalk), #ffffff 45%, var(--color-mist))",
        }}
      >
        <div className="max-w-7xl mx-auto space-y-6">
          {topSlot}
          {loading && <p style={{ color: "rgba(23,25,28,0.5)" }}>Chargement...</p>}
          {error && (
            <div className="flex items-center gap-3">
              <p style={{ color: "#dc2626" }}>{error}</p>
              <button
                onClick={reload}
                className="px-3 py-1.5 rounded-full text-sm font-medium cursor-pointer"
                style={{ background: "rgba(23,25,28,0.06)", color: "var(--color-ink)" }}
              >
                Réessayer
              </button>
            </div>
          )}

          {data && (
            <>
              <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                <StatTile
                  label="Sites suivis"
                  value={String(data.total_sites)}
                  hint={`Dernier audit : ${formatLastAudit(data.last_audit_finished_at)}`}
                />
                <StatTile
                  label="Joignables via l'Agent"
                  value={`${data.methode_counts["Agent"] ?? 0} / ${data.total_sites}`}
                  hint="Les autres sont analysés par scraping"
                />
                <StatTile
                  label="Sites en erreur HTTP"
                  value={String(data.http_erreur.length)}
                  hint="Accueil en 4xx / 5xx"
                  alert={data.http_erreur.length > 0}
                  onClick={() => goTab("problemes", "erreur")}
                />
                <StatTile
                  label="Plugins à mettre à jour"
                  value={String(data.plugin_frequency.length)}
                  hint="Plugins distincts, tous sites confondus"
                  onClick={() => goTab("plugins")}
                />
              </div>

              <div className="flex flex-wrap gap-2">
                {([
                  ["problemes", "Sites à problème", problemCount],
                  ["plugins", "Mettre à jour", data.plugin_frequency.length],
                  ["themes", "Thèmes", data.sites_trop_de_themes.length],
                  ["breakdance", "Licences Breakdance", data.breakdance_licenses_a_verifier.length],
                  ["gestion", "Gérer un plugin", null],
                ] as [RecapTab, string, number | null][]).map(([id, label, count]) => (
                  <button
                    key={id}
                    onClick={() => goTab(id)}
                    className="px-4 py-2 rounded-full text-sm font-medium cursor-pointer transition-colors"
                    style={
                      tab === id
                        ? { background: "var(--color-ink)", color: "var(--color-white)" }
                        : { background: "rgba(23,25,28,0.06)", color: "var(--color-ink)" }
                    }
                  >
                    {label}
                    {count !== null && <span style={{ opacity: 0.6 }}> {count}</span>}
                  </button>
                ))}
                <div className="ml-auto flex items-center gap-3">
                  {refresh?.error && (
                    <span className="text-xs" style={{ color: "#dc2626" }}>
                      {refresh.error}
                    </span>
                  )}
                  {refresh && !refresh.error && refresh.total > 0 && (
                    <span className="text-xs" style={{ color: "rgba(23,25,28,0.5)" }}>
                      {refresh.running
                        ? `${refresh.done} / ${refresh.total} sites relus…`
                        : `Terminé : ${refresh.done} / ${refresh.total} sites.`}
                    </span>
                  )}
                  <button
                    onClick={handleRefresh}
                    disabled={!!refresh?.running}
                    title="Relit chaque site (plugins, mises à jour, thèmes, licences, versions). Les scores IA et les erreurs HTTP ne sont pas recalculés : il faut un audit."
                    className="px-4 py-2 rounded-full text-sm font-medium cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                    style={{ background: "var(--color-neon)", color: "var(--color-ink)" }}
                  >
                    {refresh?.running ? "Actualisation…" : "Actualiser (hors IA)"}
                  </button>
                </div>
              </div>

              {/* Onglets légers gardés montés (masqués) : une mise à jour en cours, les sélections et les
                  résultats ✓/✗ survivent à un changement d'onglet. « Gérer un plugin » charge ses
                  propres listes : monté seulement quand il est ouvert. */}
              <div hidden={tab !== "problemes"} className="space-y-6">
                <ProblemsTab data={data} problemTab={problemTab} onProblemTab={setProblemTab} />
              </div>
              <div hidden={tab !== "plugins"}>
                <UpdatePluginsTab plugins={data.plugin_frequency} bd={bd} />
              </div>
              <div hidden={tab !== "themes"}>
                <ThemesTab sites={data.sites_trop_de_themes} />
              </div>
              <div hidden={tab !== "breakdance"}>
                <BreakdanceTab sites={data.breakdance_licenses_a_verifier} bd={bd} />
              </div>

              {tab === "gestion" && (
                <ManagePluginTab
                  scope={scope}
                  reloadKey={retryCount}
                  onChanged={reload}
                  initialMode={manageMode}
                  // Mode Installer dans l'URL (#ajout) : un rechargement de la page y revient.
                  onModeChange={(m) => window.history.replaceState(null, "", m === "install" ? "#ajout" : "#gestion")}
                />
              )}
            </>
          )}
        </div>
      </div>

      <BreakdanceLicenseModal bd={bd} />
    </div>
  );
}
