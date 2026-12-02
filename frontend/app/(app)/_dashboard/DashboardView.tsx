"use client";

import axios from "axios";
import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { Icon, type IconName } from "@/components/layout/icons";
import { errorDetail, useSiteJob, type Scope } from "@/lib/jobs";
import { formatAgo, formatDateTime, parseUtc } from "@/lib/format";
import { useOperations, type Operation, type OperationsState } from "@/lib/operations";
import { API_URL, type RecapData } from "../../recap/recapData";
import { TestControls } from "../../test/TestControls";

const INK = "var(--color-ink)";
const RED = "#DC2626";
const ORANGE = "#B45309";
const GREEN = "#087A61";
const GREY = "#8A9099";
const MUTED = "#5C636B";
const BORDER = "rgba(23,25,28,0.08)";

type Progress = { status: "idle" | "running" | "done" | "error"; percent: number; label: string };

const CAPTURE_LABEL: Record<string, string> = { accueil: "Accueil", contact: "Contact", mobile: "Mobile" };

/** Lien vers la page Sites filtrée (et, en option, la fiche d'un site ouverte). */
const sitesLink = (filtre: string, site?: string) =>
  `/sites?filtre=${filtre}${site ? `&site=${encodeURIComponent(site)}` : ""}`;

const plural = (n: number, one: string, many: string) => `${n} ${n > 1 ? many : one}`;

/** « A, B et 3 autres » : quelques noms, pour donner une idée sans tout lister. */
function someNames(names: (string | null | undefined)[], max = 2): string {
  const clean = Array.from(new Set(names.filter((n): n is string => !!n)));
  if (clean.length <= max) return clean.join(", ");
  return `${clean.slice(0, max).join(", ")} et ${clean.length - max} autre${clean.length - max > 1 ? "s" : ""}`;
}

/** « 28 novembre » */
function shortDate(value: string | null | undefined): string | null {
  const date = parseUtc(value);
  return date ? date.toLocaleDateString("fr-FR", { day: "numeric", month: "long" }) : null;
}

/** Compare deux versions « 6.8.1 » : négatif si a < b. */
function compareVersions(a: string, b: string): number {
  const pa = a.split(".").map((n) => parseInt(n, 10) || 0);
  const pb = b.split(".").map((n) => parseInt(n, 10) || 0);
  for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
    const diff = (pa[i] ?? 0) - (pb[i] ?? 0);
    if (diff) return diff;
  }
  return 0;
}

function Card({ children, className = "" }: { children: ReactNode; className?: string }) {
  return (
    <section className={`rounded-xl border ${className}`} style={{ background: "#FFFFFF", borderColor: BORDER }}>
      {children}
    </section>
  );
}

/** Récap du périmètre, rechargé à la demande. Les données précédentes restent affichées pendant le rechargement. */
function useRecap(scope: Scope, reloadKey: number) {
  const requestKey = `${scope}:${reloadKey}`;
  const [loaded, setLoaded] = useState<{ key: string; data: RecapData | null; error: string | null }>({
    key: "",
    data: null,
    error: null,
  });
  useEffect(() => {
    let cancelled = false;
    axios
      .get<RecapData>(`${API_URL}/recap`, { params: { scope } })
      .then(({ data }) => {
        if (!cancelled) setLoaded({ key: requestKey, data, error: null });
      })
      .catch(() => {
        if (cancelled) return;
        setLoaded((prev) => ({
          key: requestKey,
          data: prev.data,
          error: "Impossible de charger le tableau de bord (souvent un souci réseau passager — réessaie dans quelques secondes).",
        }));
      });
    return () => {
      cancelled = true;
    };
  }, [requestKey, scope]);
  return { data: loaded.data, loading: loaded.key !== requestKey, error: loaded.error };
}

/** Dernière version de WordPress publiée (api.wordpress.org), null si inconnue. */
function useLatestWordPress() {
  const [latest, setLatest] = useState<string | null>(null);
  useEffect(() => {
    fetch("https://api.wordpress.org/core/version-check/1.7/")
      .then((r) => r.json())
      .then((d) => setLatest(d?.offers?.[0]?.version ?? null))
      .catch(() => {});
  }, []);
  return latest;
}

/** Audit complet du parc (captures + IA + versions) : lancement et suivi de /progress, repris s'il tourne déjà. */
function useFullAudit(onDone: () => void) {
  const [progress, setProgress] = useState<Progress | null>(null);
  const [error, setError] = useState<string | null>(null);
  const running = progress?.status === "running";

  useEffect(() => {
    axios
      .get<Progress>(`${API_URL}/progress`)
      .then(({ data }) => data.status === "running" && setProgress(data))
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (!running) return;
    const interval = setInterval(async () => {
      try {
        const { data } = await axios.get<Progress>(`${API_URL}/progress`);
        if (data.status === "error") {
          setError(data.label);
          setProgress(null);
          onDone();
          return;
        }
        setProgress(data);
        if (data.status !== "running") {
          onDone();
          setTimeout(() => setProgress(null), 3000);
        }
      } catch {
        /* coupure passagère : on réessaie au prochain tick */
      }
    }, 2000);
    return () => clearInterval(interval);
    // onDone change à chaque rendu ; seul le passage à « running » doit relancer le sondage.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [running]);

  const launch = async () => {
    if (running) return;
    if (!window.confirm("Lancer un audit complet du parc ? Captures, analyse IA et versions de chaque site : c'est nettement plus long qu'une relecture.")) return;
    setError(null);
    setProgress({ status: "running", percent: 0, label: "Lancement de l'audit…" });
    try {
      await axios.post(`${API_URL}/scan`, {});
    } catch (e) {
      setProgress(null);
      const conflict = axios.isAxiosError(e) && e.response?.status === 409;
      setError(conflict ? "Un audit est déjà en cours : attends qu'il se termine." : errorDetail(e, "Échec du lancement de l'audit"));
    }
  };

  return { progress, running, error, launch };
}

function HeaderButton({
  icon,
  label,
  hint,
  onClick,
  disabled,
  dark,
}: {
  icon: IconName;
  label: string;
  hint: string;
  onClick: () => void;
  disabled: boolean;
  dark?: boolean;
}) {
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      className="flex items-center gap-3 px-4 py-2.5 rounded-lg border text-left cursor-pointer disabled:opacity-60 disabled:cursor-not-allowed"
      style={dark ? { background: INK, borderColor: "transparent" } : { background: "#FFFFFF", borderColor: "rgba(23,25,28,0.12)" }}
    >
      <span style={{ color: dark ? "var(--color-neon)" : INK }}>
        <Icon name={icon} size={16} />
      </span>
      <span>
        <span className="block text-[13px] font-semibold" style={{ color: dark ? "#FFFFFF" : INK }}>
          {label}
        </span>
        <span className="block text-[11px]" style={{ color: dark ? "rgba(255,255,255,0.6)" : MUTED }}>
          {hint}
        </span>
      </span>
    </button>
  );
}

export function DashboardView({ scope }: { scope: Scope }) {
  const [reloadKey, setReloadKey] = useState(0);
  const reload = () => setReloadKey((n) => n + 1);
  const { data, loading, error } = useRecap(scope, reloadKey);
  const operations = useOperations(scope, 5, reloadKey);
  const latestWp = useLatestWordPress();
  const audit = useFullAudit(reload);

  // « Relire les versions » : plugins, mises à jour, licences, thèmes, versions — sans captures ni IA.
  const refresh = useSiteJob<{ status: string }, "refresh">({
    kinds: ["refresh"],
    noun: () => "la relecture",
    onFinished: reload,
  });
  const refreshSites = Object.values(refresh.sites ?? {});
  const refreshDone = refreshSites.filter((s) => ["done", "error", "skipped"].includes(s.status)).length;
  const busy = audit.running || refresh.running;

  const subtitle = [
    scope === "test" ? "Échantillon de test" : "Parc",
    data && plural(data.total_sites, "site", "sites"),
    operations?.lastReadAt && `versions relues ${formatAgo(operations.lastReadAt, operations.at)}`,
    data && (shortDate(data.last_audit_finished_at) ? `dernière analyse IA le ${shortDate(data.last_audit_finished_at)}` : "aucune analyse IA"),
  ]
    .filter(Boolean)
    .join(" · ");

  return (
    <div className="px-8 py-7">
      <div className="max-w-6xl mx-auto space-y-5">
        <div className="flex flex-wrap items-center gap-4">
          <div className="flex-1 min-w-0">
            <h1 className="text-[26px] font-bold leading-tight" style={{ color: INK }}>
              Tableau de bord
            </h1>
            <p className="text-[13px] mt-0.5" style={{ color: MUTED }}>
              {subtitle}
            </p>
          </div>
          <HeaderButton
            icon="refresh"
            label={refresh.running ? `Relecture… ${refreshSites.length ? `${refreshDone} / ${refreshSites.length}` : ""}` : "Relire les versions"}
            hint="plugins, MAJ, licences · sans captures"
            onClick={() => refresh.start("refresh", "/plugins/refresh", { scope }, [])}
            disabled={busy}
          />
          {scope === "parc" && (
            <HeaderButton
              icon="scan"
              label={audit.running ? "Audit en cours…" : "Audit complet"}
              hint="captures + IA + versions · plus long"
              onClick={audit.launch}
              disabled={busy}
              dark
            />
          )}
        </div>

        {scope === "parc" && audit.progress && audit.progress.status !== "idle" && (
          <Card className="px-5 py-4">
            <div className="flex items-center justify-between mb-2 text-sm">
              <span style={{ color: MUTED }}>{audit.progress.label}</span>
              <span className="text-xs font-semibold tabular-nums" style={{ color: "var(--color-deep-teal)" }}>
                {audit.progress.percent}%
              </span>
            </div>
            <div className="h-1.5 rounded-full overflow-hidden" style={{ background: BORDER }}>
              <div className="h-full rounded-full transition-all duration-500" style={{ width: `${audit.progress.percent}%`, background: "var(--color-neon)" }} />
            </div>
          </Card>
        )}
        {[audit.error, refresh.error, refresh.finished && refresh.abortReason].filter(Boolean).map((message) => (
          <p key={String(message)} className="text-sm" style={{ color: RED }}>
            {message}
          </p>
        ))}

        {scope === "test" && <TestControls onAuditDone={reload} />}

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

        {data && (
          <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_300px] gap-5 items-start">
            <ToDoCard data={data} latestWp={latestWp} />
            <div className="space-y-5">
              <IaCard data={data} />
              <ParkCard data={data} />
              <OperationsCard state={operations} />
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

type Level = "urgent" | "surveiller" | "info";
const LEVEL: Record<Level, { label: string; color: string }> = {
  urgent: { label: "Urgent", color: RED },
  surveiller: { label: "À surveiller", color: ORANGE },
  info: { label: "Info", color: GREY },
};

type ToDo = { level: Level; title: string; detail: string; where: string; action: string; href: string };

/** Lignes « À traiter », de la plus grave à la moins grave. */
function buildToDos(data: RecapData, latestWp: string | null): ToDo[] {
  const rows: ToDo[] = [];
  const ia = data.ia_sante;

  const broken = ia?.a_corriger ?? [];
  if (broken.length) {
    const one = broken.length === 1 ? broken[0] : null;
    rows.push({
      level: "urgent",
      title: one ? "1 site semble cassé — score IA à corriger" : `${broken.length} sites semblent cassés — score IA à corriger`,
      detail: one
        ? `${one.client} · page ${CAPTURE_LABEL[one.pire_capture] ?? one.pire_capture} ${one.pire_score} %`
        : someNames(broken.map((s) => s.client)),
      where: "Fiche du site, capture",
      action: one ? "Voir la capture" : "Voir les sites",
      href: sitesLink("ia-a-corriger", one?.url),
    });
  }

  if (data.http_erreur.length) {
    rows.push({
      level: "urgent",
      title: `${plural(data.http_erreur.length, "site", "sites")} en erreur HTTP`,
      detail: someNames(data.http_erreur.map((s) => `${s.client} (${s.http_status})`)),
      where: "Sites, filtré",
      action: "Voir",
      href: sitesLink("erreur-http"),
    });
  }

  // Mises à jour de plugins : une par (plugin, site). Les critiques sont urgentes, les autres pour info.
  const critical = data.plugin_frequency.flatMap((p) => p.sites.filter((s) => s.risk === "CRITIQUE").map((s) => ({ plugin: p.plugin_name, url: s.url })));
  const allUpdates = data.plugin_frequency.reduce((n, p) => n + p.sites_count, 0);
  if (critical.length) {
    rows.push({
      level: "urgent",
      title: `${plural(critical.length, "mise à jour critique", "mises à jour critiques")} de plugins`,
      detail: `${someNames(critical.map((c) => c.plugin))} sur ${plural(new Set(critical.map((c) => c.url)).size, "site", "sites")}`,
      where: "Plugins › Mises à jour",
      action: "Mettre à jour",
      href: "/plugins#plugins",
    });
  }

  const outdatedWp = latestWp ? (data.wp_versions ?? []).filter((s) => compareVersions(s.version, latestWp) < 0) : [];
  if (outdatedWp.length) {
    const versions = Array.from(new Set(outdatedWp.map((s) => s.version))).sort(compareVersions);
    rows.push({
      level: "urgent",
      title: "WordPress à mettre à jour",
      detail: `${plural(outdatedWp.length, "site", "sites")} en ${versions.slice(0, 3).join(" / ")}${versions.length > 3 ? "…" : ""} → ${latestWp}`,
      where: "Sites, filtré",
      action: "Mettre à jour",
      href: sitesLink("wp-a-mettre-a-jour"),
    });
  }

  const licenses = data.breakdance_licenses_a_verifier;
  if (licenses.length) {
    rows.push({
      level: "surveiller",
      title: `${plural(licenses.length, "licence Breakdance", "licences Breakdance")} à vérifier`,
      detail: someNames(licenses.map((s) => s.client)),
      where: "Plugins › Licences Breakdance",
      action: "Vérifier",
      href: "/plugins#breakdance",
    });
  }

  const toCheck = ia?.a_verifier ?? [];
  if (toCheck.length) {
    rows.push({
      level: "surveiller",
      title: `${plural(toCheck.length, "site", "sites")} à vérifier — score IA moyen`,
      detail: someNames(toCheck.map((s) => s.client)),
      where: "Sites, filtré",
      action: "Voir",
      href: sitesLink("ia-a-verifier"),
    });
  }

  if (data.php_obsolete.length) {
    rows.push({
      level: "surveiller",
      title: `${plural(data.php_obsolete.length, "site", "sites")} en PHP obsolète`,
      detail: someNames(data.php_obsolete.map((s) => `${s.client} (${s.php_version})`)),
      where: "Sites, filtré",
      action: "Voir",
      href: sitesLink("php-obsolete"),
    });
  }

  const others = allUpdates - critical.length;
  if (others > 0) {
    rows.push({
      level: "info",
      title: critical.length
        ? `${plural(others, "autre mise à jour", "autres mises à jour")} de plugins`
        : `${plural(others, "mise à jour", "mises à jour")} de plugins`,
      detail: critical.length ? "Risque faible ou moyen" : someNames(data.plugin_frequency.map((p) => p.plugin_name)),
      where: "Plugins › Mises à jour",
      action: "Voir",
      href: "/plugins#plugins",
    });
  }

  const themes = data.sites_trop_de_themes;
  if (themes.length) {
    const removable = themes.reduce((n, s) => n + s.themes.filter((t) => !t.is_active && !t.is_parent_of_active).length, 0);
    rows.push({
      level: "info",
      title: `${plural(themes.length, "site", "sites")} avec trop de thèmes`,
      detail:
        themes.length === 1
          ? `${themes[0].client} · ${themes[0].themes_count} thèmes installés, ${removable} supprimable${removable > 1 ? "s" : ""}`
          : `${removable} thèmes supprimables`,
      where: "Plugins › Thèmes",
      action: "Nettoyer",
      href: "/plugins#themes",
    });
  }

  return rows;
}

function ToDoCard({ data, latestWp }: { data: RecapData; latestWp: string | null }) {
  const rows = buildToDos(data, latestWp);
  return (
    <Card>
      <div className="flex items-center gap-2.5 px-5 py-4 border-b" style={{ borderColor: BORDER }}>
        <h2 className="text-base font-semibold" style={{ color: INK }}>
          À traiter
        </h2>
        <span className="text-xs font-semibold px-2 py-0.5 rounded-full tabular-nums" style={{ background: "rgba(23,25,28,0.06)", color: INK }}>
          {rows.length}
        </span>
        <span className="ml-auto text-xs" style={{ color: MUTED }}>
          Trié par gravité
        </span>
      </div>
      {rows.length === 0 ? (
        <p className="px-5 py-6 text-sm" style={{ color: MUTED }}>
          Rien à traiter pour l&apos;instant.
        </p>
      ) : (
        <ul>
          {rows.map((r, i) => {
            const level = LEVEL[r.level];
            return (
              <li key={r.title} className={`flex items-center gap-4 px-5 py-3.5 ${i ? "border-t" : ""}`} style={{ borderColor: BORDER }}>
                <span className="flex items-center gap-2 w-24 shrink-0 text-xs font-medium" style={{ color: level.color }}>
                  <span className="w-1.5 h-1.5 rounded-full" style={{ background: level.color }} />
                  {level.label}
                </span>
                <span className="flex-1 min-w-0">
                  <span className="block text-sm font-semibold" style={{ color: INK }}>
                    {r.title}
                  </span>
                  <span className="block text-xs truncate mt-0.5" style={{ color: MUTED }}>
                    {r.detail}
                    <span className="mx-1.5">·</span>
                    {r.where}
                  </span>
                </span>
                <Link
                  href={r.href}
                  className="flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-semibold border whitespace-nowrap transition-opacity hover:opacity-85"
                  style={
                    r.level === "urgent"
                      ? { background: INK, color: "#FFFFFF", borderColor: "transparent" }
                      : { background: "#FFFFFF", color: INK, borderColor: "rgba(23,25,28,0.12)" }
                  }
                >
                  {r.action}
                  <Icon name="arrowRight" size={13} />
                </Link>
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}

/** « Santé visuelle (IA) » : répartition sur le plus mauvais des 3 scores (accueil, contact, mobile). */
function IaCard({ data }: { data: RecapData }) {
  const ia = data.ia_sante;
  const date = shortDate(data.last_audit_finished_at);
  if (!ia) {
    return (
      <Card className="p-5">
        <h2 className="text-base font-semibold" style={{ color: INK }}>
          Santé visuelle (IA)
        </h2>
        <p className="text-sm mt-2" style={{ color: MUTED }}>
          Pas encore d&apos;analyse : lance un audit complet.
        </p>
      </Card>
    );
  }

  const rows = [
    { label: "À corriger", hint: "< 50 % · le site semble cassé", count: ia.a_corriger.length, color: RED, href: sitesLink("ia-a-corriger") },
    { label: "À vérifier", hint: "50 à 70 % · légers défauts", count: ia.a_verifier.length, color: ORANGE, href: sitesLink("ia-a-verifier") },
    { label: "OK", hint: "> 70 %", count: ia.ok, color: GREEN, href: "/sites" },
  ];
  const scored = rows.reduce((n, r) => n + r.count, 0);
  const outside = [ia.sans_score && `${ia.sans_score} sans score`, ia.erreur_http && `${ia.erreur_http} en erreur HTTP`].filter(Boolean);

  return (
    <Card className="p-5">
      <h2 className="text-base font-semibold" style={{ color: INK }}>
        Santé visuelle (IA)
      </h2>
      <p className="text-xs mt-0.5" style={{ color: MUTED }}>
        {date ? `Analyse du ${date}` : "Aucune analyse"} · le plus mauvais des 3 scores
      </p>

      {scored > 0 && (
        <div className="flex h-1.5 rounded-full overflow-hidden mt-3 gap-px" style={{ background: BORDER }}>
          {[...rows].reverse().map((r) => r.count > 0 && <div key={r.label} style={{ width: `${(r.count / scored) * 100}%`, background: r.color }} />)}
        </div>
      )}

      <ul className="mt-3 space-y-1">
        {rows.map((r) => (
          <li key={r.label}>
            <Link
              href={r.href}
              className="flex items-center gap-3 px-3 py-2.5 rounded-lg transition-colors hover:bg-black/[0.03]"
              style={r.color === RED && r.count > 0 ? { background: "rgba(220,38,38,0.07)" } : undefined}
            >
              <span className="w-1.5 h-1.5 rounded-full shrink-0" style={{ background: r.color }} />
              <span className="flex-1 min-w-0">
                <span className="block text-sm font-semibold" style={{ color: INK }}>
                  {r.label}
                </span>
                <span className="block text-[11px]" style={{ color: MUTED }}>
                  {r.hint}
                </span>
              </span>
              <span className="text-xl font-bold tabular-nums" style={{ color: r.color === RED && r.count > 0 ? RED : INK }}>
                {r.count}
              </span>
              <span style={{ color: GREY }}>
                <Icon name="chevronRight" size={16} />
              </span>
            </Link>
          </li>
        ))}
      </ul>
      {outside.length > 0 && (
        <p className="text-[11px] mt-2 px-3" style={{ color: MUTED }}>
          Hors classement : {outside.join(", ")}.
        </p>
      )}
    </Card>
  );
}

function ParkCard({ data }: { data: RecapData }) {
  const agent = data.methode_counts["Agent"] ?? 0;
  const scraping = data.total_sites - agent;
  const rows: { label: string; hint?: string; value: string }[] = [
    { label: "Sites suivis", value: String(data.total_sites) },
    {
      label: "Lus par l'agent",
      hint: scraping > 0 ? `${plural(scraping, "site lu", "sites lus")} par scraping` : "Tous les sites",
      value: `${agent} / ${data.total_sites}`,
    },
    { label: "Erreurs HTTP", hint: "Accueil en 4xx / 5xx", value: String(data.http_erreur.length) },
    { label: "PHP obsolète", hint: "Version < 8.1", value: String(data.php_obsolete.length) },
  ];
  return (
    <Card className="p-5">
      <h2 className="text-base font-semibold mb-3" style={{ color: INK }}>
        État du parc
      </h2>
      <dl className="space-y-3">
        {rows.map((r) => (
          <div key={r.label} className="flex items-center gap-3">
            <dt className="flex-1 min-w-0">
              <span className="block text-[13px]" style={{ color: INK }}>
                {r.label}
              </span>
              {r.hint && (
                <span className="block text-[11px]" style={{ color: MUTED }}>
                  {r.hint}
                </span>
              )}
            </dt>
            <dd className="text-lg font-bold tabular-nums" style={{ color: INK }}>
              {r.value}
            </dd>
          </div>
        ))}
      </dl>
    </Card>
  );
}

const ACTION_NOUN: Record<string, string> = {
  install: "Installation",
  delete: "Suppression",
  deactivate: "Désactivation",
  activate: "Activation",
  breakdance: "Installation",
};

function operationTitle(op: Operation): string {
  if (op.kind === "audit") return op.scope === "test" ? "Audit de test" : "Audit complet";
  if (op.kind === "refresh") return "Relecture des versions";
  const noun = ACTION_NOUN[op.kind] ?? op.kind;
  const name = op.detail ?? (op.kind === "breakdance" ? "Breakdance" : null);
  if (!name) return noun;
  return `${noun} ${/^[aeiouyhéèêàâîôû]/i.test(name) ? "d'" : "de "}${name}`;
}

function operationSummary(op: Operation): string {
  if (op.status === "error") return `Échec${op.detail ? ` : ${op.detail}` : ""}`;
  if (op.kind === "audit") return op.detail ?? "Terminé";
  const total = op.total ?? 0;
  if (op.errors || op.skipped) {
    return [`${op.ok ?? 0} réussi${(op.ok ?? 0) > 1 ? "s" : ""}`, op.errors && `${op.errors} en erreur`, op.skipped && `${op.skipped} ignoré${op.skipped > 1 ? "s" : ""}`]
      .filter(Boolean)
      .join(", ");
  }
  return total === 1 ? "1 site" : `${op.ok ?? 0} / ${total} sites`;
}

function OperationsCard({ state }: { state: OperationsState | null }) {
  return (
    <Card className="p-5">
      <h2 className="text-base font-semibold mb-3" style={{ color: INK }}>
        Dernières opérations
      </h2>
      {!state ? (
        <p className="text-sm" style={{ color: MUTED }}>
          Chargement…
        </p>
      ) : state.operations.length === 0 ? (
        <p className="text-sm" style={{ color: MUTED }}>
          Aucune opération enregistrée pour l&apos;instant.
        </p>
      ) : (
        <ul className="space-y-3">
          {state.operations.map((op, i) => {
            const failed = op.status === "error";
            const color = failed ? RED : op.errors ? ORANGE : GREEN;
            return (
              <li key={`${op.finished_at}-${i}`} className="flex items-start gap-2.5">
                <span className="mt-0.5" style={{ color }}>
                  <Icon name={failed || op.errors ? "alertCircle" : "checkCircle"} size={15} />
                </span>
                <span className="flex-1 min-w-0">
                  <span className="block text-[13px] font-semibold truncate" style={{ color: INK }}>
                    {operationTitle(op)}
                    {op.scope === "test" && op.kind !== "audit" && (
                      <span className="ml-1.5 text-[10px] font-bold" style={{ color: ORANGE }}>
                        TEST
                      </span>
                    )}
                  </span>
                  <span className="block text-[11px] truncate" style={{ color: MUTED }} title={formatDateTime(op.finished_at)}>
                    {operationSummary(op)} · {formatAgo(op.finished_at, state.at)}
                  </span>
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}
