"use client";

import axios from "axios";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Icon } from "@/components/layout/icons";
import { PageHeading } from "@/components/layout/AppShell";
import { type Scope } from "@/lib/jobs";
import { formatDateTime } from "@/lib/format";
import { isWordPressOutdated, useLatestWordPress } from "@/lib/wordpress";
import { SiteDrawer } from "./SiteDrawer";
import {
  CAPTURE_LABEL,
  FILTERS,
  compareSites,
  domainOf,
  iaColor,
  isFilter,
  isHttpError,
  matchesFilter,
  type Filter,
  type SiteOverview,
} from "./sitesData";

const API_URL = "/api/backend";
const INK = "var(--color-ink)";
const MUTED = "#5C636B";
const RED = "#DC2626";
const ORANGE = "#B45309";
const GREEN = "#087A61";
const BORDER = "rgba(23,25,28,0.08)";

const PER_PAGE = 25;

type Overview = { sites: SiteOverview[]; last_audit_finished_at: string | null };

/** Sites du périmètre, rechargés à la demande ; les données précédentes restent affichées pendant le rechargement. */
function useOverview(scope: Scope, reloadKey: number) {
  const requestKey = `${scope}:${reloadKey}`;
  const [loaded, setLoaded] = useState<{ key: string; data: Overview | null; error: string | null }>({ key: "", data: null, error: null });
  useEffect(() => {
    let cancelled = false;
    axios
      .get<Overview>(`${API_URL}/sites/overview`, { params: { scope } })
      .then(({ data }) => {
        if (!cancelled) setLoaded({ key: requestKey, data, error: null });
      })
      .catch(() => {
        if (!cancelled) setLoaded((prev) => ({ key: requestKey, data: prev.data, error: "Impossible de charger les sites (souci réseau passager ?)." }));
      });
    return () => {
      cancelled = true;
    };
  }, [requestKey, scope]);
  return { data: loaded.data, loading: loaded.key !== requestKey, error: loaded.error };
}

function IaCell({ site }: { site: SiteOverview }) {
  if (isHttpError(site)) {
    return (
      <span className="text-xs font-semibold" style={{ color: RED }}>
        HTTP {site.http_status}
      </span>
    );
  }
  const score = site.ia.pire_score;
  if (score == null) {
    return (
      <span className="text-xs" style={{ color: MUTED }}>
        —
      </span>
    );
  }
  const color = iaColor(score);
  return (
    <span className="inline-flex items-center gap-2">
      <span className="px-2 py-0.5 rounded-md text-xs font-bold tabular-nums" style={{ color, background: `${color}14` }}>
        {score} %
      </span>
      {site.ia.classe !== "ok" && site.ia.pire_capture && (
        <span className="text-xs" style={{ color: MUTED }}>
          {CAPTURE_LABEL[site.ia.pire_capture]}
        </span>
      )}
      {site.verdict && (
        <span className="text-[11px]" style={{ color: site.verdict.verdict === "broken" ? RED : GREEN }} title="Verdict enregistré">
          {site.verdict.verdict === "broken" ? "cassé ✓" : "fausse alerte"}
        </span>
      )}
    </span>
  );
}

export function SitesView({ scope }: { scope: Scope }) {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const rawFilter = params.get("filtre");
  const filter: Filter = isFilter(rawFilter) ? rawFilter : "tous";
  const openUrl = params.get("site");

  const [reloadKey, setReloadKey] = useState(0);
  const reload = useCallback(() => setReloadKey((n) => n + 1), []);
  const { data, loading, error } = useOverview(scope, reloadKey);
  const latestWp = useLatestWordPress();
  const [search, setSearch] = useState("");
  // Page courante, liée au filtre et à la recherche : en changer ramène à la page 1.
  const listKey = `${filter}|${search}`;
  const [pageState, setPageState] = useState({ key: listKey, page: 1 });

  // Filtre et fiche ouverte dans l'URL : les liens du tableau de bord y mènent directement.
  const setParams = useCallback(
    (next: { filtre?: Filter; site?: string | null }) => {
      const p = new URLSearchParams(params.toString());
      if (next.filtre !== undefined) {
        if (next.filtre === "tous") p.delete("filtre");
        else p.set("filtre", next.filtre);
      }
      if (next.site !== undefined) {
        if (next.site) p.set("site", next.site);
        else p.delete("site");
      }
      const query = p.toString();
      router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
    },
    [params, pathname, router]
  );
  const closeDrawer = useCallback(() => setParams({ site: null }), [setParams]);

  const sites = useMemo(() => data?.sites ?? [], [data]);
  const counts = useMemo(
    () => Object.fromEntries(FILTERS.map((f) => [f.id, sites.filter((s) => matchesFilter(s, f.id, latestWp)).length])) as Record<Filter, number>,
    [sites, latestWp]
  );
  const visible = useMemo(() => {
    const q = search.trim().toLowerCase();
    return sites
      .filter((s) => matchesFilter(s, filter, latestWp))
      .filter((s) => !q || s.client.toLowerCase().includes(q) || s.url.toLowerCase().includes(q))
      .sort((a, b) => compareSites(a, b, latestWp));
  }, [sites, filter, search, latestWp]);
  const opened = openUrl ? sites.find((s) => s.url === openUrl) : undefined;
  const totalPages = Math.max(1, Math.ceil(visible.length / PER_PAGE));
  const page = Math.min(pageState.key === listKey ? pageState.page : 1, totalPages);
  const setPage = (next: number) => setPageState({ key: listKey, page: next });
  const pageSites = visible.slice((page - 1) * PER_PAGE, page * PER_PAGE);

  return (
    <div className="px-8 py-7">
      <div className="space-y-5">
        <PageHeading
          title="Sites"
          subtitle={
            data
              ? `${sites.length} site${sites.length > 1 ? "s" : ""}${scope === "test" ? " dans l'échantillon" : ""} · dernier audit complet : ${formatDateTime(data.last_audit_finished_at, "aucun")}`
              : undefined
          }
        />

        <div className="flex flex-wrap items-center gap-2">
          {FILTERS.map((f) => {
            const active = f.id === filter;
            const count = counts[f.id] ?? 0;
            return (
              <button
                key={f.id}
                onClick={() => setParams({ filtre: f.id })}
                className="px-3 py-1.5 rounded-full text-[13px] font-medium cursor-pointer transition-colors border"
                style={
                  active
                    ? { background: INK, color: "#FFFFFF", borderColor: "transparent" }
                    : { background: "#FFFFFF", color: count ? INK : "#9AA0A6", borderColor: BORDER }
                }
              >
                {f.label}
                <span className="ml-1.5 tabular-nums" style={{ opacity: 0.6 }}>
                  {count}
                </span>
              </button>
            );
          })}
          <input
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Chercher un site…"
            className="ml-auto w-56 px-3 py-1.5 rounded-lg border text-sm"
            style={{ borderColor: "rgba(23,25,28,0.12)", background: "#FFFFFF", color: INK }}
          />
        </div>

        {error && <p className="text-sm" style={{ color: RED }}>{error}</p>}

        <div className="rounded-xl border overflow-hidden" style={{ background: "#FFFFFF", borderColor: BORDER }}>
          <div
            className="grid grid-cols-[minmax(0,2.2fr)_minmax(0,1.4fr)_minmax(0,1fr)_minmax(0,1fr)_minmax(0,0.7fr)_minmax(0,0.9fr)_20px] gap-4 px-5 py-2.5 text-[11px] font-semibold uppercase tracking-wide border-b"
            style={{ color: MUTED, borderColor: BORDER, background: "rgba(23,25,28,0.02)" }}
          >
            <span>Site</span>
            <span>IA (pire score)</span>
            <span>Mises à jour</span>
            <span>WordPress</span>
            <span>PHP</span>
            <span>Licence</span>
            <span />
          </div>

          {loading && !data ? (
            <p className="px-5 py-10 text-center text-sm" style={{ color: MUTED }}>
              Chargement…
            </p>
          ) : visible.length === 0 ? (
            <p className="px-5 py-10 text-center text-sm" style={{ color: MUTED }}>
              {sites.length === 0 ? "Aucun site : lance un audit pour remplir la liste." : "Aucun site pour ce filtre."}
            </p>
          ) : (
            <ul>
              {pageSites.map((s) => {
                const wpOld = isWordPressOutdated(s.wp_version, latestWp);
                const breakdance = s.licenses.breakdance;
                return (
                  <li key={s.url} className="border-b last:border-0" style={{ borderColor: BORDER }}>
                    <button
                      onClick={() => setParams({ site: s.url })}
                      className="w-full grid grid-cols-[minmax(0,2.2fr)_minmax(0,1.4fr)_minmax(0,1fr)_minmax(0,1fr)_minmax(0,0.7fr)_minmax(0,0.9fr)_20px] gap-4 items-center px-5 py-3 text-left cursor-pointer transition-colors hover:bg-black/[0.02]"
                      style={openUrl === s.url ? { background: "rgba(23,25,28,0.04)" } : undefined}
                    >
                      <span className="min-w-0">
                        <span className="block text-sm font-semibold truncate" style={{ color: INK }}>
                          {s.client}
                        </span>
                        <span className="block text-xs truncate" style={{ color: MUTED }}>
                          {domainOf(s.url)}
                        </span>
                      </span>
                      <span>
                        <IaCell site={s} />
                      </span>
                      <span className="text-[13px]">
                        {s.updates_count === 0 ? (
                          <span style={{ color: GREEN }}>À jour</span>
                        ) : (
                          <span style={{ color: s.maj_critique ? RED : INK }}>
                            {s.updates_count} plugin{s.updates_count > 1 ? "s" : ""}
                            {s.maj_critique && <span className="ml-1 text-[11px] font-semibold">· critique</span>}
                          </span>
                        )}
                      </span>
                      <span className="text-[13px] tabular-nums" style={{ color: wpOld ? ORANGE : INK }}>
                        {s.wp_version && s.wp_version !== "N/A" ? s.wp_version : "—"}
                        {wpOld && <span className="text-[11px]"> → {latestWp}</span>}
                      </span>
                      <span className="text-[13px] tabular-nums" style={{ color: s.php_obsolete ? ORANGE : INK }}>
                        {s.php_version && s.php_version !== "N/A" ? s.php_version.split(".").slice(0, 2).join(".") : "—"}
                      </span>
                      <span className="text-[13px]">
                        {!breakdance ? (
                          <span style={{ color: MUTED }}>—</span>
                        ) : breakdance.valid === true ? (
                          <span style={{ color: GREEN }}>Active</span>
                        ) : (
                          <span style={{ color: ORANGE }}>{breakdance.valid === false ? "Inactive" : "À vérifier"}</span>
                        )}
                      </span>
                      <span style={{ color: "#8A9099" }}>
                        <Icon name="chevronRight" size={16} />
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        {visible.length > PER_PAGE && (
          <div className="flex items-center justify-between gap-4 text-sm">
            <span style={{ color: MUTED }}>
              {(page - 1) * PER_PAGE + 1}–{Math.min(page * PER_PAGE, visible.length)} sur {visible.length} sites · page {page} / {totalPages}
            </span>
            <div className="flex gap-2">
              {[
                { label: "← Précédent", target: page - 1, disabled: page <= 1 },
                { label: "Suivant →", target: page + 1, disabled: page >= totalPages },
              ].map((b) => (
                <button
                  key={b.label}
                  onClick={() => setPage(b.target)}
                  disabled={b.disabled}
                  className="px-3 py-1.5 rounded-lg text-xs font-medium border cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                  style={{ background: "#FFFFFF", borderColor: BORDER, color: INK }}
                >
                  {b.label}
                </button>
              ))}
            </div>
          </div>
        )}
      </div>

      {opened && <SiteDrawer key={opened.url} site={opened} scope={scope} latestWp={latestWp} onClose={closeDrawer} onChanged={reload} />}
    </div>
  );
}
