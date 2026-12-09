"use client";

import axios from "axios";
import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { API_URL, errorDetail, type Scope } from "@/lib/jobs";
import { formatDateTime } from "@/lib/format";
import { BORDER, DANGER_OUTLINE, GREEN, INK, MUTED, ORANGE, RED, SECONDARY_OUTLINE, iaClasseColor } from "@/lib/ui";
import { isWordPressOutdated } from "@/lib/wordpress";
import {
  CAPTURES,
  CAPTURE_LABEL,
  captureUrl,
  domainOf,
  isHttpError,
  siteIssues,
  type Capture,
  type SiteOverview,
} from "./sitesData";

type ActionState = { status: "loading" | "success" | "error"; message?: string };

const RISK_COLOR: Record<string, string> = { CRITIQUE: RED, "ÉLEVÉ": "#C2410C", MOYEN: ORANGE, FAIBLE: GREEN };

function Section({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <section className="px-6 py-5 border-t" style={{ borderColor: BORDER }}>
      <div className="flex items-baseline gap-3 mb-3">
        <h3 className="text-[13px] font-semibold uppercase tracking-wide flex-1" style={{ color: MUTED }}>
          {title}
        </h3>
        {aside}
      </div>
      {children}
    </section>
  );
}

function ActionButton({ state, label, onClick, danger }: { state?: ActionState; label: string; onClick: () => void; danger?: boolean }) {
  const text =
    state?.status === "loading" ? "…" : state?.status === "success" ? "✓ Fait" : state?.status === "error" ? "✗ Erreur" : label;
  return (
    <button
      onClick={onClick}
      disabled={state?.status === "loading" || state?.status === "success"}
      title={state?.status === "error" ? state.message : undefined}
      className="shrink-0 px-2.5 py-1 rounded-md text-xs font-semibold cursor-pointer disabled:cursor-not-allowed disabled:opacity-70 border"
      style={
        state?.status === "success"
          ? { color: GREEN, borderColor: "rgba(8,122,97,0.3)", background: "rgba(8,122,97,0.06)" }
          : state?.status === "error" || danger
            ? DANGER_OUTLINE
            : { color: INK, borderColor: "rgba(23,25,28,0.15)", background: "#FFFFFF" }
      }
    >
      {text}
    </button>
  );
}

/**
 * Fiche d'un site, en panneau à droite : captures (la ou les captures en cause en rouge, agrandissables),
 * verdict sur l'alerte de l'IA, versions, mises à jour de plugins, licences et thèmes, avec leurs actions.
 */
export function SiteDrawer({
  site,
  scope,
  latestWp,
  onClose,
  onChanged,
}: {
  site: SiteOverview;
  scope: Scope;
  latestWp: string | null;
  onClose: () => void;
  onChanged: () => void;
}) {
  const [zoom, setZoom] = useState<Capture | null>(null);
  const [actions, setActions] = useState<Record<string, ActionState>>({});
  const [verdictSaving, setVerdictSaving] = useState(false);
  const [verdictError, setVerdictError] = useState<string | null>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      if (zoom) setZoom(null);
      else onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [zoom, onClose]);

  const run = async (key: string, path: string, body: Record<string, unknown>, fallback: string) => {
    setActions((prev) => ({ ...prev, [key]: { status: "loading" } }));
    try {
      await axios.post(`${API_URL}${path}`, body);
      setActions((prev) => ({ ...prev, [key]: { status: "success" } }));
      onChanged(); // le backend a relu le site : on recharge la liste
    } catch (e) {
      setActions((prev) => ({ ...prev, [key]: { status: "error", message: errorDetail(e, fallback) } }));
    }
  };

  const setVerdict = async (verdict: "broken" | "healthy" | null) => {
    setVerdictSaving(true);
    setVerdictError(null);
    try {
      await axios.post(`${API_URL}/ia-verdicts`, { url: site.url, scope, verdict });
      onChanged();
    } catch (e) {
      setVerdictError(errorDetail(e, "Verdict non enregistré"));
    } finally {
      setVerdictSaving(false);
    }
  };

  const shots = CAPTURES.filter((c) => site.captures[c]);
  const takenAt = shots.map((c) => site.captures[c]?.taken_at).find(Boolean);
  const issues = siteIssues(site, latestWp);
  const flagged = site.ia.classe === "a_corriger" || site.ia.classe === "a_verifier";
  const wpOutdated = isWordPressOutdated(site.wp_version, latestWp);
  const errors = Object.entries(actions).filter(([, a]) => a.status === "error");

  return (
    <>
      <div className="fixed inset-0 z-40" style={{ background: "rgba(23,25,28,0.25)" }} onClick={onClose} />
      <aside
        className="fixed top-0 right-0 bottom-0 z-50 w-full max-w-[580px] overflow-y-auto shadow-2xl"
        style={{ background: "#FFFFFF" }}
        role="dialog"
        aria-label={`Fiche de ${site.client}`}
      >
        <header className="sticky top-0 z-10 flex items-start gap-3 px-6 py-5 border-b" style={{ background: "#FFFFFF", borderColor: BORDER }}>
          <div className="flex-1 min-w-0">
            <h2 className="text-lg font-bold truncate" style={{ color: INK }}>
              {site.client}
            </h2>
            <a href={site.url} target="_blank" rel="noopener noreferrer" className="text-[13px] hover:underline" style={{ color: MUTED }}>
              {domainOf(site.url)} ↗
            </a>
            {issues.length > 0 && (
              <div className="flex flex-wrap gap-1.5 mt-2.5">
                {issues.map((i) => (
                  <span
                    key={i.label}
                    className="px-2 py-0.5 rounded-full text-[11px] font-semibold"
                    style={i.level === 0 ? { background: "rgba(220,38,38,0.08)", color: RED } : { background: "rgba(180,83,9,0.08)", color: ORANGE }}
                  >
                    {i.label}
                  </span>
                ))}
              </div>
            )}
          </div>
          <button onClick={onClose} className="p-1.5 rounded-md cursor-pointer hover:bg-black/5 text-xl leading-none" style={{ color: MUTED }} aria-label="Fermer">
            ×
          </button>
        </header>

        <section className="px-6 py-5">
          <div className="flex items-baseline gap-3 mb-3">
            <h3 className="text-[13px] font-semibold uppercase tracking-wide flex-1" style={{ color: MUTED }}>
              Captures
            </h3>
            {takenAt && (
              <span className="text-xs" style={{ color: MUTED }}>
                {formatDateTime(takenAt)}
              </span>
            )}
          </div>
          {isHttpError(site) && (
            <p className="text-xs mb-3" style={{ color: RED }}>
              L&apos;accueil répond {site.http_status} : la capture montre une page d&apos;erreur, son score IA n&apos;a pas de sens.
            </p>
          )}
          {site.maintenance_bloquee && (
            <p className="text-xs mb-3" style={{ color: RED }}>
              Le site affichait encore « Briefly unavailable for scheduled maintenance » après une minute d&apos;attente :
              une mise à jour WordPress a sans doute échoué. Le score IA de ces captures n&apos;a pas de sens.
            </p>
          )}
          {shots.length === 0 ? (
            <p className="text-sm" style={{ color: MUTED }}>
              Aucune capture disponible : elles sont faites par l&apos;audit complet.
            </p>
          ) : (
            <div className="grid grid-cols-3 gap-3">
              {CAPTURES.map((c) => {
                const shot = site.captures[c];
                if (!shot) {
                  return (
                    <div key={c} className="rounded-lg border border-dashed flex items-center justify-center text-xs aspect-[3/4]" style={{ borderColor: BORDER, color: MUTED }}>
                      {CAPTURE_LABEL[c]} : pas de capture
                    </div>
                  );
                }
                const color = iaClasseColor(shot.classe);
                const problem = shot.classe === "a_corriger" || shot.classe === "a_verifier";
                return (
                  <button key={c} onClick={() => setZoom(c)} className="text-left cursor-zoom-in group">
                    <div
                      className="rounded-lg overflow-hidden aspect-[3/4] bg-neutral-100"
                      style={{ border: problem ? `2px solid ${color}` : `1px solid ${BORDER}` }}
                    >
                      {/* eslint-disable-next-line @next/next/no-img-element -- capture servie par le backend via le proxy authentifié */}
                      <img src={captureUrl(site, c, scope)} alt={`Capture ${CAPTURE_LABEL[c]}`} className="w-full h-full object-cover object-top group-hover:opacity-90" loading="lazy" />
                    </div>
                    <div className="flex items-center justify-between mt-1.5 text-xs">
                      <span style={{ color: INK }}>{CAPTURE_LABEL[c]}</span>
                      <span className="font-semibold tabular-nums" style={{ color }}>
                        {shot.score != null ? `${shot.score} %` : "—"}
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>
          )}

          {flagged && (
            <div className="mt-5 rounded-lg p-4" style={{ background: "rgba(23,25,28,0.03)" }}>
              <p className="text-[13px] font-semibold" style={{ color: INK }}>
                L&apos;IA signale ce site : pire score {site.ia.pire_score} %
                {site.ia.pire_capture && ` sur la capture ${CAPTURE_LABEL[site.ia.pire_capture]}`}.
              </p>
              <p className="text-xs mt-0.5 mb-3" style={{ color: MUTED }}>
                Ton avis range les captures signalées dans le jeu d&apos;entraînement, pour corriger le modèle.
              </p>
              {site.verdict ? (
                <div className="flex flex-wrap items-center gap-3">
                  <span className="text-sm font-semibold" style={{ color: site.verdict.verdict === "broken" ? RED : GREEN }}>
                    {site.verdict.verdict === "broken" ? "✓ Noté : le site est bien cassé" : "✓ Noté : fausse alerte de l'IA"}
                  </span>
                  <span className="text-xs" style={{ color: MUTED }}>
                    {formatDateTime(site.verdict.decided_at)}
                  </span>
                  <button
                    onClick={() => setVerdict(site.verdict?.verdict === "broken" ? "healthy" : "broken")}
                    disabled={verdictSaving}
                    className="text-xs underline cursor-pointer disabled:opacity-50"
                    style={{ color: MUTED }}
                  >
                    Changer d&apos;avis
                  </button>
                  <button onClick={() => setVerdict(null)} disabled={verdictSaving} className="text-xs underline cursor-pointer disabled:opacity-50" style={{ color: MUTED }}>
                    Annuler
                  </button>
                  {site.verdict.verdict === "broken" && (
                    <Link href="/actions" className="text-xs font-semibold underline" style={{ color: RED }}>
                      Voir dans Actions à mener →
                    </Link>
                  )}
                </div>
              ) : (
                <div className="flex flex-wrap gap-2">
                  <button
                    onClick={() => setVerdict("broken")}
                    disabled={verdictSaving}
                    className="px-3.5 py-2 rounded-lg text-sm font-semibold cursor-pointer disabled:opacity-50"
                    style={{ background: RED, color: "#FFFFFF" }}
                  >
                    Le site est bien cassé
                  </button>
                  <button
                    onClick={() => setVerdict("healthy")}
                    disabled={verdictSaving}
                    className="px-3.5 py-2 rounded-lg text-sm font-semibold border cursor-pointer disabled:opacity-50"
                    style={SECONDARY_OUTLINE}
                  >
                    Fausse alerte de l&apos;IA
                  </button>
                </div>
              )}
              {verdictError && (
                <p className="text-xs mt-2" style={{ color: RED }}>
                  {verdictError}
                </p>
              )}
            </div>
          )}
        </section>

        <Section title="Versions">
          <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-2 text-sm">
            <dt style={{ color: MUTED }}>WordPress</dt>
            <dd className="flex items-center gap-2" style={{ color: INK }}>
              <span>{site.wp_version ?? "—"}</span>
              {wpOutdated && (
                <>
                  <span style={{ color: ORANGE }}>→ {latestWp}</span>
                  <span className="ml-auto">
                    <ActionButton
                      state={actions["core"]}
                      label="Mettre à jour"
                      onClick={() => run("core", "/update-core", { url: site.url }, "Échec de la mise à jour de WordPress")}
                    />
                  </span>
                </>
              )}
            </dd>
            <dt style={{ color: MUTED }}>PHP</dt>
            <dd style={{ color: site.php_obsolete ? ORANGE : INK }}>
              {site.php_version ?? "—"}
              {site.php_obsolete && " · obsolète"}
            </dd>
            {site.builder && site.builder !== "Inconnu" && site.builder !== "N/A" && (
              <>
                <dt style={{ color: MUTED }}>Builder</dt>
                <dd style={{ color: INK }}>{site.builder}</dd>
              </>
            )}
            {site.theme && site.theme !== "N/A" && (
              <>
                <dt style={{ color: MUTED }}>Thème actif</dt>
                <dd style={{ color: INK }}>{site.theme}</dd>
              </>
            )}
            <dt style={{ color: MUTED }}>Lecture</dt>
            <dd style={{ color: INK }}>
              {site.methode === "Agent" ? "Agent WeRocket" : site.methode ?? "—"}
              {site.refreshed_at && <span style={{ color: MUTED }}> · relu le {formatDateTime(site.refreshed_at)}</span>}
            </dd>
          </dl>
        </Section>

        <Section title={`Plugins à mettre à jour (${site.updates.length})`}>
          {site.updates.length === 0 ? (
            <p className="text-sm" style={{ color: MUTED }}>
              Tous les plugins sont à jour.
            </p>
          ) : (
            <ul className="space-y-2">
              {site.updates.map((u) => (
                <li key={u.slug} className="flex items-center gap-3 text-sm">
                  <span className="w-1.5 h-1.5 rounded-full shrink-0" style={{ background: RISK_COLOR[u.risk] ?? "#8A9099" }} />
                  <span className="flex-1 min-w-0">
                    <span className="block font-medium truncate" style={{ color: INK }}>
                      {u.name}
                      {u.versions && <span className="font-normal" style={{ color: MUTED }}> · {u.versions}</span>}
                      {u.is_active === false && (
                        <span
                          className="ml-2 px-1.5 py-0.5 rounded text-[11px] font-medium"
                          style={{ background: "rgba(23,25,28,0.06)", color: MUTED }}
                          title="Plugin installé mais désactivé : s'il ne sert pas, mieux vaut le supprimer"
                        >
                          inactif
                        </span>
                      )}
                    </span>
                    {u.message && (
                      <span className="block text-xs truncate" style={{ color: RISK_COLOR[u.risk] ?? MUTED }} title={u.message}>
                        {u.risk.toLowerCase()} : {u.message}
                      </span>
                    )}
                  </span>
                  {u.updatable && (
                    <ActionButton
                      state={actions[`plugin:${u.slug}`]}
                      label="Mettre à jour"
                      onClick={() => run(`plugin:${u.slug}`, "/update-plugin", { url: site.url, plugin_slug: u.slug }, "Échec de la mise à jour")}
                    />
                  )}
                </li>
              ))}
            </ul>
          )}
        </Section>

        {site.inactive_plugins.length > 0 && (
          <Section title={`Plugins inactifs (${site.inactive_plugins.length})`}>
            <p className="text-xs mb-3" style={{ color: MUTED }}>
              Installés mais désactivés : s&apos;ils ne servent pas, mieux vaut les supprimer (leurs fichiers restent sur le
              serveur, une faille peut s&apos;y exploiter).
            </p>
            <ul className="space-y-2">
              {site.inactive_plugins.map((p) => {
                const update = site.updates.find((u) => u.plugin_path === p.path);
                return (
                  <li key={p.path} className="flex items-center gap-3 text-sm">
                    <span className="flex-1 min-w-0 truncate" style={{ color: INK }}>
                      {p.name} {p.version && <span style={{ color: MUTED }}>{p.version}</span>}
                      {update?.risk === "CRITIQUE" && (
                        <span className="ml-2 text-[11px] font-semibold" style={{ color: RED }}>
                          faille critique
                        </span>
                      )}
                    </span>
                    <Link
                      href={`/plugins?onglet=supprimer&plugin=${encodeURIComponent(p.path)}&site=${encodeURIComponent(site.url)}`}
                      className="shrink-0 px-2.5 py-1 rounded-md text-xs font-semibold border"
                      style={DANGER_OUTLINE}
                    >
                      Supprimer
                    </Link>
                  </li>
                );
              })}
            </ul>
          </Section>
        )}

        {Object.keys(site.licenses).length > 0 && (
          <Section title="Licences">
            <ul className="space-y-1.5 text-sm">
              {Object.entries(site.licenses).map(([key, lic]) => (
                <li key={key} className="flex items-center gap-2">
                  <span className="capitalize font-medium" style={{ color: INK }}>
                    {key}
                  </span>
                  <span style={{ color: lic.valid === true ? GREEN : lic.valid === false ? RED : ORANGE }}>
                    {lic.valid === true ? "active" : lic.valid === false ? "inactive" : "à vérifier"}
                  </span>
                  {lic.expires && <span style={{ color: MUTED }}>· jusqu&apos;au {lic.expires.split(" ")[0].split("-").reverse().join("/")}</span>}
                  {lic.plugin_version && <span style={{ color: MUTED }}>· v{lic.plugin_version}</span>}
                </li>
              ))}
            </ul>
          </Section>
        )}

        {site.themes.length > 0 && (
          <Section title={`Thèmes installés (${site.themes.length})`}>
            <ul className="space-y-2">
              {site.themes.map((t) => {
                const removable = !t.is_active && !t.is_parent_of_active;
                return (
                  <li key={t.slug} className="flex items-center gap-3 text-sm">
                    <span className="flex-1 min-w-0 truncate" style={{ color: INK }}>
                      {t.name} <span style={{ color: MUTED }}>{t.version}</span>
                      {t.is_active && <span style={{ color: GREEN }}> · actif</span>}
                      {t.is_parent_of_active && <span style={{ color: MUTED }}> · parent du thème actif</span>}
                    </span>
                    {removable && (
                      <ActionButton
                        state={actions[`theme:${t.slug}`]}
                        label="Supprimer"
                        danger
                        onClick={() => {
                          if (!window.confirm(`Supprimer définitivement le thème « ${t.name} » de ${site.client} ? Cette action est irréversible.`)) return;
                          void run(`theme:${t.slug}`, "/delete-theme", { url: site.url, theme_slug: t.slug }, "Échec de la suppression");
                        }}
                      />
                    )}
                  </li>
                );
              })}
            </ul>
          </Section>
        )}

        {errors.length > 0 && (
          <div className="px-6 pb-6 space-y-1">
            {errors.map(([key, a]) => (
              <p key={key} className="text-xs" style={{ color: RED }}>
                {a.message}
              </p>
            ))}
          </div>
        )}
      </aside>

      {zoom && site.captures[zoom] && (
        <div className="fixed inset-0 z-[60] flex flex-col items-center justify-center p-6 cursor-zoom-out" style={{ background: "rgba(10,11,12,0.88)" }} onClick={() => setZoom(null)}>
          {/* eslint-disable-next-line @next/next/no-img-element -- capture servie par le backend via le proxy authentifié */}
          <img src={captureUrl(site, zoom, scope)} alt={`Capture ${CAPTURE_LABEL[zoom]} de ${site.client}`} className="max-w-full max-h-[85vh] rounded-lg shadow-2xl object-contain" />
          <p className="mt-3 text-sm text-white">
            {site.client} · {CAPTURE_LABEL[zoom]} ·{" "}
            <span style={{ color: site.captures[zoom]?.classe === "ok" ? "#4ADE80" : "#FCA5A5" }}>
              score {site.captures[zoom]?.score ?? "—"} %
            </span>
          </p>
          <div className="mt-2 flex gap-2" onClick={(e) => e.stopPropagation()}>
            {shots.map((c) => (
              <button
                key={c}
                onClick={() => setZoom(c)}
                className="px-3 py-1 rounded-full text-xs font-medium cursor-pointer"
                style={c === zoom ? { background: "#FFFFFF", color: INK } : { background: "rgba(255,255,255,0.15)", color: "#FFFFFF" }}
              >
                {CAPTURE_LABEL[c]}
              </button>
            ))}
          </div>
        </div>
      )}
    </>
  );
}
