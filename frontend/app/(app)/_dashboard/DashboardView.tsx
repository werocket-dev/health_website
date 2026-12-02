"use client";

import axios from "axios";
import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { PageHeading } from "@/components/layout/AppShell";
import { errorDetail, useSiteJob, type Scope } from "@/lib/jobs";
import { formatAgo, formatDateTime } from "@/lib/format";
import { API_URL, type IaSiteScore, type RecapData } from "../../recap/recapData";
import { TestControls } from "../../test/TestControls";

const RED = "#DC2626";
const ORANGE = "#D97706";
const GREEN = "#087A61";
const GREY = "#8A9099";
const MUTED = "#5C636B";

type Operation = {
  kind: string;
  status: "done" | "error";
  scope: Scope | null;
  detail: string | null;
  started_at: string | null;
  finished_at: string;
  total?: number;
  ok?: number;
  errors?: number;
  skipped?: number;
};

type Progress = { status: "idle" | "running" | "done" | "error"; percent: number; label: string };

const CAPTURE_LABEL: Record<string, string> = { accueil: "Accueil", contact: "Contact", mobile: "Mobile" };

const OPERATION_LABEL: Record<string, string> = {
  audit: "Audit",
  refresh: "Relecture des versions",
  install: "Installation",
  delete: "Suppression",
  deactivate: "Désactivation",
  activate: "Activation",
  breakdance: "Installation Breakdance",
};

/** Lien vers la page Sites filtrée (et, en option, la fiche d'un site ouverte). */
const sitesLink = (filtre: string, site?: string) =>
  `/sites?filtre=${filtre}${site ? `&site=${encodeURIComponent(site)}` : ""}`;

function Panel({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <section className="rounded-xl border p-5" style={{ background: "#FFFFFF", borderColor: "rgba(23,25,28,0.08)" }}>
      <div className="flex items-baseline gap-3 mb-4">
        <h2 className="text-[15px] font-semibold flex-1" style={{ color: "var(--color-ink)" }}>
          {title}
        </h2>
        {aside && (
          <span className="text-xs" style={{ color: MUTED }}>
            {aside}
          </span>
        )}
      </div>
      {children}
    </section>
  );
}

function Dot({ color }: { color: string }) {
  return <span className="inline-block w-2 h-2 rounded-full shrink-0" style={{ background: color }} />;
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
      .then(({ data }) => !cancelled && setLoaded({ key: requestKey, data, error: null }))
      .catch(
        () =>
          !cancelled &&
          setLoaded((prev) => ({
            key: requestKey,
            data: prev.data,
            error: "Impossible de charger le tableau de bord (souvent un souci réseau passager — réessaie dans quelques secondes).",
          }))
      );
    return () => {
      cancelled = true;
    };
  }, [requestKey, scope]);
  // Données d'un autre périmètre : on ne les montre pas le temps du chargement.
  const sameScope = loaded.key.startsWith(`${scope}:`);
  return { data: sameScope ? loaded.data : null, loading: loaded.key !== requestKey, error: sameScope ? loaded.error : null };
}

function useOperations(reloadKey: number) {
  const [state, setState] = useState<{ operations: Operation[]; at: number } | null>(null);
  useEffect(() => {
    let cancelled = false;
    axios
      .get<{ operations: Operation[] }>(`${API_URL}/operations`, { params: { limit: 6 } })
      .then(({ data }) => !cancelled && setState({ operations: data.operations, at: Date.now() }))
      .catch(() => !cancelled && setState((prev) => prev ?? { operations: [], at: Date.now() }));
    return () => {
      cancelled = true;
    };
  }, [reloadKey]);
  return state;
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

export function DashboardView({ scope }: { scope: Scope }) {
  const [reloadKey, setReloadKey] = useState(0);
  const reload = () => setReloadKey((n) => n + 1);
  const { data, loading, error } = useRecap(scope, reloadKey);
  const operations = useOperations(reloadKey);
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

  return (
    <div className="p-8">
      <div className="max-w-7xl mx-auto space-y-6">
        <PageHeading
          title="Tableau de bord"
          subtitle={
            data
              ? `${data.total_sites} site${data.total_sites > 1 ? "s" : ""}${scope === "test" ? " dans l'échantillon" : " suivis"} · dernier audit : ${formatDateTime(data.last_audit_finished_at, "aucun pour l'instant")}`
              : scope === "test"
                ? "Échantillon de test"
                : "Parc complet"
          }
          actions={
            <>
              <button
                onClick={() => refresh.start("refresh", "/plugins/refresh", { scope }, [])}
                disabled={busy}
                title="Relit chaque site : plugins, mises à jour, licences, thèmes, versions. Sans captures ni analyse IA."
                className="px-4 py-2 rounded-lg text-sm font-medium border cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                style={{ background: "#FFFFFF", borderColor: "rgba(23,25,28,0.15)", color: "var(--color-ink)" }}
              >
                {refresh.running ? `Relecture… ${refreshSites.length ? `${refreshDone} / ${refreshSites.length}` : ""}` : "Relire les versions"}
              </button>
              {scope === "parc" && (
                <button
                  onClick={audit.launch}
                  disabled={busy}
                  title="Captures, analyse IA et versions de chaque site du parc."
                  className="px-4 py-2 rounded-lg text-sm font-semibold cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                  style={{ background: "var(--color-neon)", color: "var(--color-ink)" }}
                >
                  {audit.running ? "Audit en cours…" : "Audit complet"}
                </button>
              )}
            </>
          }
        />

        {scope === "parc" && audit.progress && audit.progress.status !== "idle" && (
          <div className="rounded-xl border px-5 py-4" style={{ background: "#FFFFFF", borderColor: "rgba(23,25,28,0.08)" }}>
            <div className="flex items-center justify-between mb-2 text-sm">
              <span style={{ color: MUTED }}>{audit.progress.label}</span>
              <span className="text-xs font-semibold tabular-nums" style={{ color: "var(--color-deep-teal)" }}>
                {audit.progress.percent}%
              </span>
            </div>
            <div className="h-1.5 rounded-full overflow-hidden" style={{ background: "rgba(23,25,28,0.08)" }}>
              <div className="h-full rounded-full transition-all duration-500" style={{ width: `${audit.progress.percent}%`, background: "var(--color-neon)" }} />
            </div>
          </div>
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
              style={{ background: "rgba(23,25,28,0.06)", color: "var(--color-ink)" }}
            >
              Réessayer
            </button>
          </div>
        )}

        {data && (
          <>
            <div className="grid grid-cols-1 lg:grid-cols-5 gap-6">
              <div className="lg:col-span-3">
                <ToDoPanel data={data} />
              </div>
              <div className="lg:col-span-2">
                <IaPanel data={data} />
              </div>
            </div>
            <div className="grid grid-cols-1 lg:grid-cols-5 gap-6">
              <div className="lg:col-span-2">
                <ParkPanel data={data} />
              </div>
              <div className="lg:col-span-3">
                <OperationsPanel state={operations} />
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

/** « À traiter » : un problème par ligne, du plus grave au moins grave. Seules les lignes non nulles. */
function ToDoPanel({ data }: { data: RecapData }) {
  const ia = data.ia_sante;
  const rows: { color: string; label: string; hint: string; count: number; href: string }[] = [
    { color: RED, label: "Sites cassés selon l'IA", hint: "Pire capture sous 50 %", count: ia?.a_corriger.length ?? 0, href: sitesLink("ia-a-corriger") },
    { color: RED, label: "Sites en erreur HTTP", hint: "Accueil en 4xx / 5xx", count: data.http_erreur.length, href: sitesLink("erreur-http") },
    { color: RED, label: "Mises à jour critiques", hint: "Sites avec une mise à jour de sécurité critique", count: data.maj_critiques ?? 0, href: "/plugins#plugins" },
    { color: ORANGE, label: "Licences Breakdance à vérifier", hint: "Jamais contrôlées ou invalides", count: data.breakdance_licenses_a_verifier.length, href: "/plugins#breakdance" },
    { color: ORANGE, label: "Sites à vérifier (IA)", hint: "Pire capture entre 50 et 70 %", count: ia?.a_verifier.length ?? 0, href: sitesLink("ia-a-verifier") },
    { color: ORANGE, label: "PHP obsolète", hint: "Version de PHP plus maintenue", count: data.php_obsolete.length, href: sitesLink("php-obsolete") },
    { color: GREY, label: "Plugins à mettre à jour", hint: "Plugins distincts, tous sites confondus", count: data.plugin_frequency.length, href: "/plugins#plugins" },
    { color: GREY, label: "Sites avec trop de thèmes", hint: "Plus de 3 thèmes installés", count: data.sites_trop_de_themes.length, href: "/plugins#themes" },
  ].filter((r) => r.count > 0);

  return (
    <Panel title="À traiter" aside={rows.length ? "Du plus urgent au moins urgent" : undefined}>
      {rows.length === 0 ? (
        <p className="text-sm" style={{ color: MUTED }}>
          Rien à traiter pour l&apos;instant.
        </p>
      ) : (
        <ul className="divide-y" style={{ borderColor: "rgba(23,25,28,0.06)" }}>
          {rows.map((r) => (
            <li key={r.label}>
              <Link href={r.href} className="flex items-center gap-3 py-2.5 px-2 -mx-2 rounded-lg hover:bg-black/[0.03] transition-colors">
                <Dot color={r.color} />
                <span className="flex-1 min-w-0">
                  <span className="block text-sm font-medium" style={{ color: "var(--color-ink)" }}>
                    {r.label}
                  </span>
                  <span className="block text-xs" style={{ color: MUTED }}>
                    {r.hint}
                  </span>
                </span>
                <span className="text-lg font-semibold tabular-nums" style={{ color: r.color === GREY ? "var(--color-ink)" : r.color }}>
                  {r.count}
                </span>
                <span className="text-sm" style={{ color: GREY }} aria-hidden="true">
                  →
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

/** « Santé visuelle (IA) » : répartition sur le pire des 3 captures, et les sites les plus touchés. */
function IaPanel({ data }: { data: RecapData }) {
  const ia = data.ia_sante;
  const date = formatDateTime(data.last_audit_finished_at, "");
  if (!ia) {
    return (
      <Panel title="Santé visuelle (IA)">
        <p className="text-sm" style={{ color: MUTED }}>
          Pas encore d&apos;analyse : lance un audit complet.
        </p>
      </Panel>
    );
  }

  const tiles = [
    { label: "À corriger", hint: "< 50 %", count: ia.a_corriger.length, color: RED, href: sitesLink("ia-a-corriger") },
    { label: "À vérifier", hint: "50–70 %", count: ia.a_verifier.length, color: ORANGE, href: sitesLink("ia-a-verifier") },
    { label: "OK", hint: "> 70 %", count: ia.ok, color: GREEN, href: null },
  ];
  const worst: (IaSiteScore & { filtre: string })[] = [
    ...ia.a_corriger.map((s) => ({ ...s, filtre: "ia-a-corriger" })),
    ...ia.a_verifier.map((s) => ({ ...s, filtre: "ia-a-verifier" })),
  ].slice(0, 5);
  const others = [ia.sans_score && `${ia.sans_score} sans score`, ia.erreur_http && `${ia.erreur_http} en erreur HTTP`].filter(Boolean);

  return (
    <Panel title="Santé visuelle (IA)" aside={date ? `Analyse du ${date}` : undefined}>
      <div className="grid grid-cols-3 gap-2 mb-4">
        {tiles.map((t) => {
          const content = (
            <>
              <span className="block text-2xl font-semibold tabular-nums" style={{ color: t.color }}>
                {t.count}
              </span>
              <span className="block text-xs font-medium" style={{ color: "var(--color-ink)" }}>
                {t.label}
              </span>
              <span className="block text-[11px]" style={{ color: MUTED }}>
                {t.hint}
              </span>
            </>
          );
          const style = { background: `${t.color}0F`, border: `1px solid ${t.color}33` };
          return t.href ? (
            <Link key={t.label} href={t.href} className="rounded-lg px-3 py-2.5 hover:shadow-sm transition-shadow" style={style}>
              {content}
            </Link>
          ) : (
            <div key={t.label} className="rounded-lg px-3 py-2.5" style={style}>
              {content}
            </div>
          );
        })}
      </div>

      {worst.length > 0 && (
        <ul className="space-y-0.5">
          {worst.map((s) => (
            <li key={s.url}>
              <Link
                href={sitesLink(s.filtre, s.url)}
                className="flex items-center gap-2 py-1.5 px-2 -mx-2 rounded-md text-sm hover:bg-black/[0.03] transition-colors"
              >
                <span className="flex-1 min-w-0 truncate" style={{ color: "var(--color-ink)" }}>
                  {s.client}
                </span>
                <span className="text-xs" style={{ color: MUTED }}>
                  {CAPTURE_LABEL[s.pire_capture] ?? s.pire_capture}
                </span>
                <span
                  className="text-xs font-semibold tabular-nums px-1.5 py-0.5 rounded"
                  style={{ color: s.filtre === "ia-a-corriger" ? RED : ORANGE, background: "rgba(23,25,28,0.04)" }}
                >
                  {s.pire_score} %
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
      <p className="text-[11px] mt-3" style={{ color: MUTED }}>
        Pire score des 3 captures (accueil, contact, mobile).{others.length > 0 && ` Hors classement : ${others.join(", ")}.`}
      </p>
    </Panel>
  );
}

function ParkPanel({ data }: { data: RecapData }) {
  const agent = data.methode_counts["Agent"] ?? 0;
  const rows: [string, string][] = [
    ["Sites suivis", String(data.total_sites)],
    ["Joignables via l'Agent", `${agent} / ${data.total_sites}`],
    ["Mises à jour en attente", String(data.updates_pending ?? "—")],
    ["Plugins à mettre à jour", String(data.plugin_frequency.length)],
    ["PHP obsolète", String(data.php_obsolete.length)],
    ["Dernier audit complet", formatDateTime(data.last_audit_finished_at, "aucun")],
  ];
  return (
    <Panel title="État du parc">
      <dl className="space-y-2.5">
        {rows.map(([label, value]) => (
          <div key={label} className="flex items-baseline gap-3 text-sm">
            <dt className="flex-1" style={{ color: MUTED }}>
              {label}
            </dt>
            <dd className="font-medium tabular-nums text-right" style={{ color: "var(--color-ink)" }}>
              {value}
            </dd>
          </div>
        ))}
      </dl>
    </Panel>
  );
}

function operationTitle(op: Operation): string {
  const base = OPERATION_LABEL[op.kind] ?? op.kind;
  if (op.kind === "audit") return op.scope === "test" ? "Audit de test" : "Audit complet";
  if (op.kind === "refresh" || op.kind === "breakdance" || !op.detail) return base;
  // Chemin de plugin (dossier/fichier.php) ou slug de zip : on garde le nom du dossier.
  return `${base} · ${op.detail.split("/")[0]}`;
}

function operationResult(op: Operation): { text: string; color: string } {
  if (op.status === "error") return { text: `Échec${op.detail ? ` : ${op.detail}` : ""}`, color: RED };
  if (op.total === undefined) return { text: op.detail ?? "Terminé", color: MUTED };
  const parts = [`${op.ok ?? 0} / ${op.total} réussis`];
  if (op.errors) parts.push(`${op.errors} en erreur`);
  if (op.skipped) parts.push(`${op.skipped} ignorés`);
  return { text: parts.join(" · "), color: op.errors ? ORANGE : MUTED };
}

function OperationsPanel({ state }: { state: { operations: Operation[]; at: number } | null }) {
  return (
    <Panel title="Dernières opérations">
      {!state ? (
        <p className="text-sm" style={{ color: MUTED }}>
          Chargement…
        </p>
      ) : state.operations.length === 0 ? (
        <p className="text-sm" style={{ color: MUTED }}>
          Aucune opération enregistrée pour l&apos;instant.
        </p>
      ) : (
        <ul className="space-y-2.5">
          {state.operations.map((op, i) => {
            const result = operationResult(op);
            return (
              <li key={`${op.finished_at}-${i}`} className="flex items-start gap-3 text-sm">
                <span className="pt-1.5">
                  <Dot color={op.status === "error" ? RED : op.errors ? ORANGE : GREEN} />
                </span>
                <span className="flex-1 min-w-0">
                  <span className="block font-medium truncate" style={{ color: "var(--color-ink)" }}>
                    {operationTitle(op)}
                    {op.scope === "test" && op.kind !== "audit" && (
                      <span className="ml-2 text-[11px] font-semibold" style={{ color: "#B45309" }}>
                        TEST
                      </span>
                    )}
                  </span>
                  <span className="block text-xs truncate" style={{ color: result.color }}>
                    {result.text}
                  </span>
                </span>
                <span className="text-xs whitespace-nowrap pt-0.5" style={{ color: MUTED }} title={formatDateTime(op.finished_at)}>
                  {formatAgo(op.finished_at, state.at)}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </Panel>
  );
}
