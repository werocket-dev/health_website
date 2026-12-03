"use client";

import axios from "axios";
import { useEffect, useMemo, useState } from "react";
import { Card } from "@/components/ui/Card";
import { JobResults } from "@/components/ui/JobResults";
import { plural } from "@/lib/format";
import { useResumeJob, useSiteJob, type Scope } from "@/lib/jobs";
import { AddPluginTab } from "./AddPluginTab";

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

/** Trois modes : installer depuis un zip, basculer l'état (activer ou désactiver selon le site), ou supprimer. */
export type Mode = "install" | "state" | "delete";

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

/** Aide affichée en tête de chaque mode (l'onglet lui-même est dans la page Plugins). */
const MODE_HELP: Record<Mode, string> = {
  install:
    "Installe un plugin depuis un zip sur les sites choisis. S'il est déjà présent, il est remplacé et garde son état actif ou inactif.",
  state:
    "Chaque site propose l'action inverse de son état : Désactiver s'il est actif, Activer s'il est inactif. La désactivation ne touche pas aux fichiers ; à l'activation, WordPress vérifie les versions minimales de WP et de PHP, et les plugins requis.",
  delete: "Le plugin est désactivé puis ses fichiers sont effacés. Cette action est irréversible.",
};

/** Action proposée pour un site en mode Activer / Désactiver (null : état inconnu, site lu sans l'agent). */
const toggleFor = (site: Site): Action | null =>
  site.is_active === true ? "deactivate" : site.is_active === false ? "activate" : null;

// Plugins dont la désactivation casse l'affichage ou la boutique d'un site : avertissement renforcé.
const CRITICAL_PLUGINS = ["breakdance", "woocommerce", "elementor", "oxygen", "bricks"];

const isCritical = (plugin: InstalledPlugin) => CRITICAL_PLUGINS.includes(plugin.plugin_path.split("/")[0].toLowerCase());


/**
 * Installer, activer / désactiver ou supprimer un plugin. Le mode est choisi par les onglets de la
 * page (le parent remonte le composant à chaque changement : la sélection repart de zéro).
 */
/**
 * Double confirmation d'une suppression de plugin (partagée avec l'onglet Mises à jour) : une fenêtre de
 * confirmation, puis le mot « supprimer » à retaper, pour qu'un clic réflexe ne suffise pas.
 * `sites` : « 3 sites », ou le nom du site.
 */
export function confirmPluginDeletion(pluginName: string, sites: string): boolean {
  const confirmed = window.confirm(
    `Supprimer définitivement "${pluginName}" sur ${sites} ?\n\n` +
      "Le plugin est désactivé puis ses fichiers sont effacés. " +
      "Cette action est irréversible et s'applique à de vrais sites clients."
  );
  if (!confirmed) return false;
  const typed = window.prompt(`Pour confirmer la suppression sur ${sites}, tape : supprimer`);
  return typed?.trim().toLowerCase() === "supprimer";
}

export function ManagePluginTab({
  scope,
  reloadKey,
  onChanged,
  mode: chosenMode,
  onModeChange,
  onBusyChange,
  preselect,
}: {
  scope: Scope;
  reloadKey: number;
  onChanged: () => void;
  mode: Mode;
  /** Demande de changement de mode : un job repris ailleurs (installation, activation…) s'affiche dans son mode. */
  onModeChange: (mode: Mode) => void;
  /** Prévenu quand un job démarre ou se termine : le parent bloque alors ses onglets. */
  onBusyChange?: (busy: boolean) => void;
  /** Plugin (dossier/fichier.php) à ouvrir, et site à cocher : lien « Supprimer » de la fiche d'un site. */
  preselect?: { pluginPath: string; url: string | null };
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

  // Installation en cours dans le mode Installer : les onglets sont bloqués, comme pendant un job ici.
  const [installRunning, setInstallRunning] = useState(false);
  // Plugin demandé (lien « Supprimer » d'une fiche de site) : seul dans la liste, déjà déplié, jusqu'à ce
  // qu'on cherche autre chose ou qu'on demande tous les plugins.
  const [onlyPath, setOnlyPath] = useState<string | null>(preselect?.pluginPath ?? null);
  const [query, setQuery] = useState("");
  const [expanded, setExpanded] = useState<string | null>(preselect?.pluginPath ?? null);
  const [selected, setSelected] = useState<Record<string, Set<string>>>(
    preselect?.url ? { [preselect.pluginPath]: new Set([preselect.url]) } : {}
  );

  // Nom du plugin du job affiché ; pour un job repris après un changement de page, son slug.
  const [jobPlugin, setJobPlugin] = useState<string | null>(null);
  const job = useSiteJob<SiteJob, Action>({
    kinds: ["activate", "deactivate", "delete"],
    noun: (a) => ACTIONS[a].noun,
    onUpdate: (status) => setJobPlugin((prev) => prev ?? (typeof status.slug === "string" ? status.slug : null)),
    onFinished: onChanged, // recharge le récap et la liste : état actif/inactif à jour, plugin supprimé retiré
  });
  const running = job.running;
  // Un job d'activation, de désactivation ou de suppression s'affiche dans les modes liste : s'il tourne
  // (repris à l'ouverture de l'onglet, par exemple), on n'affiche pas l'écran d'installation.
  const mode: Mode = running && chosenMode === "install" ? "state" : chosenMode;

  // Job d'activation, de désactivation ou de suppression repris pendant que l'onglet Installer est ouvert :
  // l'onglet suit le contenu affiché.
  useEffect(() => {
    if (mode !== chosenMode) onModeChange(mode);
  }, [mode, chosenMode, onModeChange]);

  const busy = running || installRunning;
  useEffect(() => {
    onBusyChange?.(busy);
  }, [busy, onBusyChange]);

  // Installation lancée avant un changement de page : on rouvre le mode Installer, qui en reprend le suivi.
  useResumeJob(["install"], () => {
    if (chosenMode !== "install") onModeChange("install");
  });

  /** Sites cochables : tous pour la suppression, ceux dont l'état est connu pour activer/désactiver. */
  const selectable = (site: Site) => mode === "delete" || toggleFor(site) !== null;

  // Sans recherche : tous les plugins (la liste défile). Avec : par nom de plugin, ou par site
  // (alors seuls les sites correspondants sont listés).
  const view = useMemo(() => {
    if (onlyPath) return plugins.filter((p) => p.plugin_path === onlyPath);
    const q = query.trim().toLowerCase();
    if (!q) return plugins;
    return plugins.flatMap((p) => {
      const nameMatch = p.plugin_name.toLowerCase().includes(q) || p.plugin_path.toLowerCase().includes(q);
      const sites = nameMatch
        ? p.sites
        : p.sites.filter((s) => s.client.toLowerCase().includes(q) || s.url.toLowerCase().includes(q));
      return sites.length === 0 ? [] : [{ ...p, sites, sites_count: sites.length }];
    });
  }, [plugins, query, onlyPath]);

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
    if (action === "delete") return confirmPluginDeletion(plugin.plugin_name, sites);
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

    setJobPlugin(plugin.plugin_name);
    const done = await job.start(action, `/plugins/${action}`, { plugin_path: plugin.plugin_path, urls, scope }, urls);
    // Les sites traités sortent de la sélection : leur état a changé, le bouton s'inverse au rechargement.
    if (done) {
      setSelected((prev) => {
        const next = new Set(prev[plugin.plugin_path] ?? []);
        for (const u of urls) next.delete(u);
        return { ...prev, [plugin.plugin_path]: next };
      });
    }
  };

  const clientByUrl = useMemo(() => new Map(plugins.flatMap((p) => p.sites.map((s) => [s.url, s.client] as const))), [plugins]);
  const clientOf = (url: string) => clientByUrl.get(url) ?? url;
  const jobSpec = ACTIONS[job.kind ?? "deactivate"];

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

  // Installer : écran propre (choix du zip, puis des sites), sous la même barre de modes.
  if (mode === "install") {
    return (
      <div className="space-y-6">
        <Card title="Installer ou mettre à jour un plugin">
          <p className="text-xs" style={mutedText}>
            {MODE_HELP.install}
          </p>
        </Card>
        <AddPluginTab scope={scope} onInstalled={onChanged} onRunningChange={setInstallRunning} />
      </div>
    );
  }

  return (
    <Card title="Plugins installés, par nombre de sites">
      <p className="text-xs mb-3" style={mutedText}>
        {MODE_HELP[mode]} L&apos;agent WeRocket n&apos;apparaît jamais dans cette liste. L&apos;état actif ou inactif
        n&apos;est connu que pour les sites lus par l&apos;agent : les autres ne peuvent être ni activés ni désactivés.
      </p>

      {loadError ? (
        <p className="text-sm" style={{ color: DANGER }}>
          {loadError}
        </p>
      ) : plugins.length === 0 ? (
        <p className="text-sm" style={{ color: WARNING }}>
          Aucun plugin connu : la liste est enregistrée à chaque audit (méthode Agent). Clique sur « Relire les versions »
          dans le tableau de bord pour la remplir sans audit complet.
        </p>
      ) : (
        <>
          <input
            type="search"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setOnlyPath(null);
            }}
            placeholder="Rechercher un plugin ou un site (nom, URL)…"
            className="w-full mb-4 px-3 py-2 rounded-lg border text-sm"
            style={{ borderColor: "rgba(23,25,28,0.15)", color: "var(--color-ink)" }}
          />
          {onlyPath && (
            <p className="text-xs mb-3" style={mutedText}>
              Seul le plugin demandé est affiché.{" "}
              <button onClick={() => setOnlyPath(null)} className="underline cursor-pointer" style={{ color: "var(--color-ink)" }}>
                Afficher tous les plugins
              </button>
            </p>
          )}
          {view.length === 0 && (
            <p className="text-sm" style={mutedText}>
              {onlyPath ? "Ce plugin n'est plus installé sur le périmètre affiché." : "Aucun plugin ni site ne correspond à cette recherche."}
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

      <JobResults
        sites={job.sites}
        finished={job.finished}
        error={job.error}
        abortReason={job.abortReason}
        title={`${jobSpec.tab}${jobPlugin ? ` — ${jobPlugin}` : ""}`}
        clientOf={clientOf}
        statusText={statusText}
      />
    </Card>
  );
}
