"use client";

import axios from "axios";
import { useEffect, useState } from "react";
import { Icon } from "@/components/layout/icons";
import { PageHeading } from "@/components/layout/AppShell";
import { API_URL, errorDetail } from "@/lib/jobs";
import { formatDateTime, plural } from "@/lib/format";
import { BORDER, GREEN, INK, MUTED, ORANGE, RED } from "@/lib/ui";
import { CAPTURE_LABEL, domainOf, type Capture } from "../sites/sitesData";

type Verdict = "broken" | "healthy";

type Label = {
  file: string; // « broken/exemple.fr_contact_20261208-133716.png »
  verdict: Verdict;
  capture: Capture | null;
  url: string | null;
  client: string | null;
  scope: string | null;
  score: number | null;
  decided_at: string | null;
  jeu_de_test: boolean;
};

type LabelsResponse = { labels: Label[]; counts: Record<Verdict, number>; jeu_de_test: number };

const FILTERS: { id: "tous" | Verdict; label: string }[] = [
  { id: "tous", label: "Toutes" },
  { id: "broken", label: "Site bien cassé" },
  { id: "healthy", label: "Fausse alerte" },
];

const VERDICT_LABEL: Record<Verdict, string> = { broken: "Cassé", healthy: "Fausse alerte" };
const VERDICT_COLOR: Record<Verdict, string> = { broken: RED, healthy: GREEN };

const imageUrl = (file: string) => `${API_URL}/ia-labels/image/${file.split("/").map(encodeURIComponent).join("/")}`;

/**
 * Espace « Entraînement IA » : les captures rangées par les avis donnés dans la fiche d'un site
 * (« le site est bien cassé » / « fausse alerte »), et le zip à télécharger pour réentraîner le modèle.
 */
export function EntrainementView() {
  const [data, setData] = useState<LabelsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<"tous" | Verdict>("tous");
  const [zoom, setZoom] = useState<Label | null>(null);

  useEffect(() => {
    axios
      .get<LabelsResponse>(`${API_URL}/ia-labels`)
      .then(({ data }) => setData(data))
      .catch((e) => setError(errorDetail(e, "Impossible de charger les captures")));
  }, []);

  useEffect(() => {
    if (!zoom) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setZoom(null);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [zoom]);

  const labels = data?.labels ?? [];
  const visible = filter === "tous" ? labels : labels.filter((l) => l.verdict === filter);
  const count = (id: "tous" | Verdict) => (id === "tous" ? labels.length : (data?.counts[id] ?? 0));

  return (
    <div className="px-8 py-7">
      <div className="space-y-5">
        <PageHeading
          title="Entraînement IA"
          subtitle={
            data
              ? `${plural(data.counts.broken, "capture")} « bien cassé » · ${plural(data.counts.healthy, "fausse alerte", "fausses alertes")}` +
                (data.jeu_de_test ? ` · ${plural(data.jeu_de_test, "capture")} du jeu de test, exclue${data.jeu_de_test > 1 ? "s" : ""} de l'entraînement` : "")
              : undefined
          }
          actions={
            labels.length > 0 && (
              <a
                href={`${API_URL}/ia-labels.zip`}
                download
                className="inline-flex items-center gap-2 px-3.5 py-2 rounded-lg text-sm font-semibold"
                style={{ background: INK, color: "#FFFFFF" }}
              >
                <Icon name="download" size={16} />
                Télécharger le jeu (zip)
              </a>
            )
          }
        />

        <p className="text-[13px] max-w-3xl" style={{ color: MUTED }}>
          Chaque avis donné dans la fiche d&apos;un site (« Le site est bien cassé » ou « Fausse alerte de l&apos;IA ») range ici
          les captures signalées par l&apos;IA. Le zip contient les dossiers <code>broken/</code> et <code>healthy/</code> et un
          fichier <code>labels.json</code>, à décompresser dans <code>scripts_entrainement/</code> pour réentraîner le modèle.
          Pour retirer une capture, annule l&apos;avis depuis la fiche du site.
        </p>

        <div className="flex flex-wrap items-center gap-2">
          {FILTERS.map((f) => {
            const active = f.id === filter;
            return (
              <button
                key={f.id}
                onClick={() => setFilter(f.id)}
                className="px-3 py-1.5 rounded-full text-[13px] font-medium cursor-pointer transition-colors border"
                style={
                  active
                    ? { background: INK, color: "#FFFFFF", borderColor: "transparent" }
                    : { background: "#FFFFFF", color: count(f.id) ? INK : "#9AA0A6", borderColor: BORDER }
                }
              >
                {f.label}
                <span className="ml-1.5 tabular-nums" style={{ opacity: 0.6 }}>
                  {count(f.id)}
                </span>
              </button>
            );
          })}
        </div>

        {error && <p className="text-sm" style={{ color: RED }}>{error}</p>}

        {!data && !error ? (
          <p className="py-10 text-center text-sm" style={{ color: MUTED }}>
            Chargement…
          </p>
        ) : data && visible.length === 0 ? (
          <div className="rounded-xl border px-5 py-10 text-center text-sm" style={{ background: "#FFFFFF", borderColor: BORDER, color: MUTED }}>
            {labels.length === 0
              ? "Aucune capture pour l'instant : donne ton avis sur une alerte de l'IA dans la fiche d'un site (page Sites)."
              : "Aucune capture pour ce filtre."}
          </div>
        ) : (
          <ul className="grid gap-4 grid-cols-[repeat(auto-fill,minmax(200px,1fr))]">
            {visible.map((l) => (
              <li key={l.file} className="rounded-xl border overflow-hidden" style={{ background: "#FFFFFF", borderColor: BORDER }}>
                <button onClick={() => setZoom(l)} className="block w-full cursor-zoom-in group" aria-label="Agrandir la capture">
                  <div className="aspect-[3/4] bg-neutral-100" style={{ borderBottom: `3px solid ${VERDICT_COLOR[l.verdict]}` }}>
                    {/* eslint-disable-next-line @next/next/no-img-element -- image servie par le backend via le proxy authentifié */}
                    <img src={imageUrl(l.file)} alt="" className="w-full h-full object-cover object-top group-hover:opacity-90" loading="lazy" />
                  </div>
                </button>
                <div className="px-3 py-2.5 space-y-1">
                  <div className="flex items-center gap-2">
                    <span className="text-xs font-semibold" style={{ color: VERDICT_COLOR[l.verdict] }}>
                      {VERDICT_LABEL[l.verdict]}
                    </span>
                    {l.score != null && (
                      <span className="ml-auto text-xs tabular-nums" style={{ color: MUTED }} title="Score de l'IA quand l'avis a été donné">
                        IA {l.score} %
                      </span>
                    )}
                  </div>
                  <p className="text-sm font-semibold truncate" style={{ color: INK }} title={l.client ?? undefined}>
                    {l.client || (l.url ? domainOf(l.url) : "Site inconnu")}
                  </p>
                  <p className="text-xs" style={{ color: MUTED }}>
                    {l.capture ? CAPTURE_LABEL[l.capture] : "Capture"} · {formatDateTime(l.decided_at)}
                  </p>
                  {(l.jeu_de_test || l.scope === "test") && (
                    <div className="flex flex-wrap gap-1.5 pt-0.5">
                      {l.jeu_de_test && (
                        <span
                          className="px-2 py-0.5 rounded-full text-[11px] font-semibold"
                          style={{ background: "rgba(180,83,9,0.08)", color: ORANGE }}
                          title="Site relu à la main pour mesurer le modèle (eval_sites.txt) : exclu de l'entraînement"
                        >
                          Jeu de test
                        </span>
                      )}
                      {l.scope === "test" && (
                        <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold" style={{ background: "rgba(23,25,28,0.06)", color: MUTED }}>
                          Onglet Test
                        </span>
                      )}
                    </div>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>

      {zoom && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-8 cursor-zoom-out"
          style={{ background: "rgba(23,25,28,0.8)" }}
          onClick={() => setZoom(null)}
          role="dialog"
          aria-label="Capture agrandie"
        >
          {/* eslint-disable-next-line @next/next/no-img-element -- image servie par le backend via le proxy authentifié */}
          <img src={imageUrl(zoom.file)} alt="" className="max-w-full max-h-full object-contain rounded-lg shadow-2xl" />
        </div>
      )}
    </div>
  );
}
