"use client";

import axios from "axios";
import { useEffect, useMemo, useState } from "react";
import { Card } from "@/components/ui/Card";
import { errorDetail, pollJob, useJobSignal, useResumeJob, type Scope } from "@/lib/jobs";

const API_URL = "/api/backend";

export type InstalledPlugin = {
  plugin_path: string;
  plugin_name: string;
  sites_count: number;
  sites: { client: string; url: string; version: string | null; is_active: boolean | null }[];
};

type Site = InstalledPlugin["sites"][number];

type SiteJob = {
  status: "pending" | "installing" | "done" | "error" | "skipped";
  message?: string;
  warning?: string;
};

type Action = "activate" | "deactivate" | "delete";

/** Deux modes : basculer l'état (activer ou désactiver selon le site), ou supprimer. */
type Mode = "state" | "delete";

const DANGER = "#dc2626";
const WARNING = "#b45309";
const mutedText = { color: "rgba(23,25,28,0.5)" };

/** Pour chaque action : libellés et couleur des boutons. */
const ACTIONS: Record<
  Action,
  {
    tab: string;
    button: string;
    color: string;
    running: string;
    done: string;
    noun: string;
  }
> = {
  activate: {
    tab: "Activer",
    button: "Activer sur la sélection",
    color: "#087A61",
    running: "Activation…",
    done: "Activé",
    noun: "l'activation",
  },
  deactivate: {
    tab: "Désactiver",
    button: "Désactiver sur la sélection",
    color: WARNING,
    running: "Désactivation…",
    done: "Désactivé",
    noun: "la désactivation",
  },
  delete: {
    tab: "Supprimer",
    button: "Supprimer sur la sélection",
    color: DANGER,
    running: "Suppression…",
    done: "Supprimé",
    noun: "la suppression",
  },
};

const MODES: Record<Mode, { tab: string; color: string; help: string }> = {
  state: {
    tab: "Activer / Désactiver",
    color: "var(--color-ink)",
    help:
      "Chaque site propose l'action inverse de son état : Désactiver s'il est actif, Activer s'il est inactif. La désactivation ne touche pas aux fichiers ; à l'activation, WordPress vérifie les versions minimales de WP et de PHP, et les plugins requis.",
  },
  delete: {
    tab: "Supprimer",
    color: DANGER,
    help: "Le plugin est désactivé puis ses fichiers sont effacés. Cette action est irréversible.",
  },
};

/** Action proposée pour un site en mode Activer / Désactiver (null : état inconnu, site lu sans l'agent). */
const toggleFor = (site: Site): Action | null =>
  site.is_active === true ? "deactivate" : site.is_active === false ? "activate" : null;

// Plugins dont la désactivation casse l'affichage ou la boutique d'un site : avertissement renforcé.
const CRITICAL_PLUGINS = ["breakdance", "woocommerce", "elementor", "oxygen", "bricks"];

const isCritical = (plugin: InstalledPlugin) => CRITICAL_PLUGINS.includes(plugin.plugin_path.split("/")[0].toLowerCase());

const plural = (n: number, word: string) => `${n} ${word}${n > 1 ? "s" : ""}`;

export function ManagePluginTab({
  scope,
  reloadKey,
  onChanged,
}: {
  scope: Scope;
  reloadKey: number;
  onChanged: () => void;
}) {
  // Liste à part du récap (volumineuse) : chargée à l'ouverture de l'onglet et après chaque rechargement.
  const [plugins, setPlugins] = useState<InstalledPlugin[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  useEffect(() => {
    axios
      .get<{ plugins: InstalledPlugin[] }>(`${API_URL}/plugins/installed`, { params: { scope } })
      .then(({ data }) => {
        setPlugins(data.plugins);
        setLoadError(null);
      })
      .catch(() => setLoadError("Impossible de charger la liste des plugins."));
  }, [scope, reloadKey]);

  const [mode, setMode] = useState<Mode>("state");
  const [query, setQuery] = useState("");
  const [expanded, setExpanded] = useState<string | null>(null);
  const [selected, setSelected] = useState<Record<string, Set<string>>>({});

  const [running, setRunning] = useState(false);
  const [launchError, setLaunchError] = useState<string | null>(null);
  const [job, setJob] = useState<Record<string, SiteJob> | null>(null);
  const [jobAction, setJobAction] = useState<Action>("deactivate");
  const [jobPlugin, setJobPlugin] = useState<string | null>(null);
  const [abortReason, setAbortReason] = useState<string | null>(null);
  const [finished, setFinished] = useState(false);

  // Changer de mode change les sites concernés : on repart d'une sélection vide.
  const chooseMode = (next: Mode) => {
    setMode(next);
    setSelected({});
  };

  /** Sites cochables : tous pour la suppression, ceux dont l'état est connu pour activer/désactiver. */
  const selectable = (site: Site) => mode === "delete" || toggleFor(site) !== null;

  // Sans recherche : tous les plugins (la liste défile). Avec : par nom de plugin, ou par site
  // (alors seuls les sites correspondants sont listés).
  const view = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return plugins;
    return plugins.flatMap((p) => {
      const nameMatch = p.plugin_name.toLowerCase().includes(q) || p.plugin_path.toLowerCase().includes(q);
      const sites = nameMatch
        ? p.sites
        : p.sites.filter((s) => s.client.toLowerCase().includes(q) || s.url.toLowerCase().includes(q));
      return sites.length === 0 ? [] : [{ ...p, sites, sites_count: sites.length }];
    });
  }, [plugins, query]);

  const toggleAll = (path: string, urls: string[], all: boolean) =>
    setSelected((prev) => {
      const next = new Set(prev[path] ?? []);
      for (const u of urls) {
        if (all) next.delete(u);
        else next.add(u);
      }
      return { ...prev, [path]: next };
    });

  const confirmAction = (plugin: InstalledPlugin, action: Action, count: number): boolean => {
    const sites = plural(count, "site");
    if (action === "delete") {
      const confirmed = window.confirm(
        `Supprimer définitivement "${plugin.plugin_name}" sur ${sites} ?\n\n` +
          "Le plugin est désactivé puis ses fichiers sont effacés. " +
          "Cette action est irréversible et s'applique à de vrais sites clients."
      );
      if (!confirmed) return false;
      // Deuxième barrière : retaper un mot, pour qu'un clic réflexe ne suffise pas.
      const typed = window.prompt(`Pour confirmer la suppression sur ${sites}, tape : supprimer`);
      return typed?.trim().toLowerCase() === "supprimer";
    }
    if (action === "deactivate") {
      const critical = isCritical(plugin)
        ? `\n\n⚠️ "${plugin.plugin_name}" est un plugin critique : le désactiver peut casser l'affichage ou la boutique du site.`
        : "";
      return window.confirm(
        `Désactiver "${plugin.plugin_name}" sur ${sites} ?\n\n` +
          "Les fichiers restent en place. Les plugins qui dépendent de celui-ci peuvent cesser de fonctionner.\n" +
          "En multisite, un plugin activé pour tout le réseau est désactivé pour tout le réseau." +
          critical
      );
    }
    return window.confirm(`Activer "${plugin.plugin_name}" sur ${sites} ?\n\nLes hooks d'activation du plugin vont s'exécuter.`);
  };

  const handleRun = async (plugin: InstalledPlugin, action: Action, urls: string[]) => {
    if (urls.length === 0 || !confirmAction(plugin, action, urls.length)) return;

    setLaunchError(null);
    setAbortReason(null);
    setFinished(false);
    setRunning(true);
    setJobAction(action);
    setJobPlugin(plugin.plugin_name);
    setJob(Object.fromEntries(urls.map((u) => [u, { status: "pending" as const }])));
    let jobId: string;
    try {
      const { data } = await axios.post<{ job_id: string }>(`${API_URL}/plugins/${action}`, {
        plugin_path: plugin.plugin_path,
        urls,
      });
      jobId = data.job_id;
    } catch (e) {
      setLaunchError(errorDetail(e, `Échec du lancement de ${ACTIONS[action].noun}`));
      setJob(null); // rien n'a été lancé : pas de lignes « En attente » qui ne bougeraient jamais
      setJobPlugin(null);
      setRunning(false);
      return;
    }
    // Les sites traités sortent de la sélection : leur état a changé, le bouton s'inverse au rechargement.
    if (await followJob(jobId, action)) {
      setSelected((prev) => {
        const next = new Set(prev[plugin.plugin_path] ?? []);
        for (const u of urls) next.delete(u);
        return { ...prev, [plugin.plugin_path]: next };
      });
    }
  };

  // Le job dure plusieurs minutes : on suit sa progression par polling. Appelé aussi pour reprendre
  // un job lancé avant un changement de page (il tourne sur le serveur, pas dans la page).
  // Renvoie true si le job est terminé.
  const followJob = async (jobId: string, kind: Action, resumed = false): Promise<boolean> => {
    setRunning(true);
    setJobAction(kind);
    try {
      const done = await pollJob<{
        finished: boolean;
        aborted_reason: string | null;
        slug: string;
        sites: Record<string, SiteJob>;
      }>(
        `/plugins/jobs/${jobId}`,
        (status) => {
          setJob(status.sites);
          setAbortReason(status.aborted_reason);
          setJobPlugin((prev) => prev ?? status.slug);
        },
        { signal: getSignal(), firstDelay: resumed ? 0 : 3000 }
      );
      if (!done) return false;
      setFinished(true);
      onChanged(); // recharge le récap et la liste : état actif/inactif à jour, plugin supprimé retiré
      return true;
    } catch (e) {
      setLaunchError(errorDetail(e, `Suivi de ${ACTIONS[kind].noun} interrompu`));
      return false;
    } finally {
      setRunning(false);
    }
  };

  const getSignal = useJobSignal();
  useResumeJob(["activate", "deactivate", "delete"], (jobId, kind) => void followJob(jobId, kind as Action, true));

  const clientByUrl = useMemo(() => new Map(plugins.flatMap((p) => p.sites.map((s) => [s.url, s.client] as const))), [plugins]);
  const clientOf = (url: string) => clientByUrl.get(url) ?? url;
  const jobEntries = job ? Object.entries(job) : [];
  const okCount = jobEntries.filter(([, j]) => j.status === "done").length;
  const errorCount = jobEntries.filter(([, j]) => j.status === "error").length;
  const jobSpec = ACTIONS[jobAction];

  const statusText = (j: SiteJob): string => {
    switch (j.status) {
      case "pending":
        return "En attente";
      case "installing":
        return jobSpec.running;
      case "done":
        return `✓ ${j.message ?? jobSpec.done}`;
      case "error":
        return `✗ Erreur${j.message ? ` — ${j.message}` : ""}`;
      case "skipped":
        return `⏭ Ignoré${j.message ? ` — ${j.message}` : ""}`;
    }
  };

  return (
    <Card title="Gérer un plugin — plugins installés, par nombre de sites">
      <div className="flex flex-wrap gap-2 mb-3">
        {(Object.keys(MODES) as Mode[]).map((m) => (
          <button
            key={m}
            onClick={() => chooseMode(m)}
            disabled={running}
            className="px-3 py-1 rounded-full text-xs font-semibold cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
            style={
              mode === m
                ? { background: MODES[m].color, color: "var(--color-white)" }
                : { background: "rgba(23,25,28,0.06)", color: "var(--color-ink)" }
            }
          >
            {MODES[m].tab}
          </button>
        ))}
      </div>
      <p className="text-xs mb-3" style={mutedText}>
        {MODES[mode].help} L&apos;agent WeRocket n&apos;apparaît jamais dans cette liste. L&apos;état actif ou inactif
        n&apos;est connu que pour les sites lus par l&apos;agent : les autres ne peuvent être ni activés ni désactivés.
      </p>

      {loadError ? (
        <p className="text-sm" style={{ color: DANGER }}>
          {loadError}
        </p>
      ) : plugins.length === 0 ? (
        <p className="text-sm" style={{ color: WARNING }}>
          Aucun plugin connu : la liste est enregistrée à chaque audit (méthode Agent). Clique sur « Actualiser (hors IA) »,
          au-dessus des onglets, pour la remplir sans audit complet.
        </p>
      ) : (
        <>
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
              Aucun plugin ni site ne correspond à cette recherche.
            </p>
          )}
          <div className="max-h-[32rem] overflow-y-auto space-y-1.5">
            {view.map((p) => {
              const isExpanded = expanded === p.plugin_path;
              const sel = selected[p.plugin_path] ?? new Set<string>();
              const eligibleUrls = p.sites.filter(selectable).map((s) => s.url);
              const allSelected = eligibleUrls.length > 0 && eligibleUrls.every((u) => sel.has(u));
              // Sélection répartie selon l'action que chaque site peut recevoir.
              const selectedFor = (a: Action) =>
                p.sites.filter((s) => sel.has(s.url) && (a === "delete" || toggleFor(s) === a)).map((s) => s.url);
              const bulk: Action[] = mode === "delete" ? ["delete"] : ["deactivate", "activate"];
              const inactiveCount = p.sites.filter((s) => s.is_active === false).length;

              return (
                <div key={p.plugin_path} className="rounded overflow-hidden" style={{ background: "rgba(23,25,28,0.02)" }}>
                  <button
                    onClick={() => setExpanded(isExpanded ? null : p.plugin_path)}
                    className="w-full flex items-center justify-between text-sm py-1.5 px-3 cursor-pointer"
                  >
                    <span className="font-medium" style={{ color: "var(--color-ink)" }}>
                      {p.plugin_name}
                    </span>
                    <div className="flex items-center gap-2">
                      {inactiveCount > 0 && (
                        <span className="text-xs" style={mutedText}>
                          {inactiveCount} inactif{inactiveCount > 1 ? "s" : ""}
                        </span>
                      )}
                      <span
                        className="px-2 py-0.5 rounded-full text-xs font-semibold"
                        style={{ background: "rgba(23,25,28,0.08)", color: "var(--color-ink)" }}
                      >
                        {plural(p.sites_count, "site")}
                      </span>
                      <span style={{ color: "rgba(23,25,28,0.4)" }}>{isExpanded ? "▲" : "▼"}</span>
                    </div>
                  </button>

                  {isExpanded && (
                    <div className="px-3 pb-3 space-y-1">
                      <div className="flex items-center justify-between py-1.5">
                        <button
                          onClick={() => toggleAll(p.plugin_path, eligibleUrls, allSelected)}
                          disabled={running || eligibleUrls.length === 0}
                          className="text-xs font-medium cursor-pointer hover:underline disabled:opacity-50 disabled:cursor-not-allowed disabled:no-underline"
                          style={{ color: "var(--color-deep-teal)" }}
                        >
                          {allSelected ? "Tout désélectionner" : "Tout sélectionner"}
                        </button>
                        <div className="flex items-center gap-2">
                          {bulk.map((a) => {
                            const urlsFor = selectedFor(a);
                            return (
                              <button
                                key={a}
                                onClick={() => handleRun(p, a, urlsFor)}
                                disabled={urlsFor.length === 0 || running}
                                className="px-3 py-1 rounded-full text-xs font-semibold cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                                style={{ background: ACTIONS[a].color, color: "var(--color-white)" }}
                              >
                                {ACTIONS[a].button} ({urlsFor.length})
                              </button>
                            );
                          })}
                        </div>
                      </div>
                      {mode === "state" && isCritical(p) && (
                        <p className="text-xs px-2" style={{ color: WARNING }}>
                          ⚠️ Plugin critique : le désactiver peut casser l&apos;affichage ou la boutique du site.
                        </p>
                      )}
                      {p.sites.map((site) => {
                        const canSelect = selectable(site);
                        const toggle = toggleFor(site);
                        return (
                          <div
                            key={site.url}
                            className="flex items-center gap-2 text-xs py-1 px-2 rounded"
                            style={{ background: "rgba(255,255,255,0.6)" }}
                          >
                            <label
                              className={`flex flex-1 items-center gap-2 ${canSelect ? "cursor-pointer" : "cursor-not-allowed"}`}
                              style={{ opacity: canSelect ? 1 : 0.55 }}
                            >
                              <input
                                type="checkbox"
                                checked={sel.has(site.url)}
                                onChange={() => toggleAll(p.plugin_path, [site.url], sel.has(site.url))}
                                disabled={running || !canSelect}
                              />
                              <span className="flex-1" style={{ color: "var(--color-ink)" }}>
                                {site.client}
                              </span>
                              <span style={mutedText}>{site.version ? `v${site.version}` : ""}</span>
                              <span
                                className="px-1.5 py-0.5 rounded-full font-semibold"
                                style={
                                  site.is_active === true
                                    ? { background: "rgba(8,122,97,0.12)", color: "#087A61" }
                                    : { background: "rgba(23,25,28,0.08)", color: "rgba(23,25,28,0.6)" }
                                }
                              >
                                {site.is_active === true ? "actif" : site.is_active === false ? "inactif" : "état inconnu"}
                              </span>
                            </label>
                            {mode === "state" && toggle && (
                              <button
                                onClick={() => handleRun(p, toggle, [site.url])}
                                disabled={running}
                                className="px-2.5 py-0.5 rounded-full text-xs font-semibold cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                                style={{ border: `1px solid ${ACTIONS[toggle].color}`, color: ACTIONS[toggle].color }}
                              >
                                {ACTIONS[toggle].tab}
                              </button>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </>
      )}

      {launchError && (
        <p className="text-sm mt-3" style={{ color: DANGER }}>
          {launchError}
        </p>
      )}
      {abortReason && (
        <p className="text-sm mt-3" style={{ color: WARNING }}>
          Job arrêté : {abortReason}. Les sites restants ont été ignorés pour ne pas aggraver un blocage.
        </p>
      )}

      {jobEntries.length > 0 && (
        <div className="mt-5">
          <p className="text-xs mb-2" style={mutedText}>
            {jobSpec.tab}
            {jobPlugin ? ` — ${jobPlugin}` : ""} :{" "}
            {finished
              ? `terminé, ${plural(okCount, "réussi")}, ${errorCount} en erreur.`
              : `${okCount + errorCount} / ${jobEntries.length} traités…`}
          </p>
          <div className="max-h-96 overflow-y-auto space-y-1">
            {jobEntries.map(([url, j]) => (
              <div
                key={url}
                className="flex items-start gap-3 text-xs py-1.5 px-2 rounded"
                style={{ background: "rgba(23,25,28,0.03)" }}
              >
                <span className="flex-1" style={{ color: "var(--color-ink)" }}>
                  {clientOf(url)}
                </span>
                <span className="text-right">
                  <span
                    style={{ color: j.status === "done" ? "#087A61" : j.status === "error" ? DANGER : "rgba(23,25,28,0.55)" }}
                  >
                    {statusText(j)}
                  </span>
                  {j.warning && (
                    <span className="block" style={{ color: WARNING }}>
                      ⚠️ {j.warning}
                    </span>
                  )}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}
    </Card>
  );
}
