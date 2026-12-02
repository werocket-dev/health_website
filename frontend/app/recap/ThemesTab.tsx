"use client";

import axios from "axios";
import { useState } from "react";
import { Card } from "@/components/ui/Card";
import { API_URL, mutedText, toggleAllIn, toggleIn, type TooManyThemesSite } from "./recapData";

type DeleteState = "loading" | "success" | "error";

/** Sites avec trop de thèmes : suppression des thèmes inutilisés (ni actif, ni parent du thème actif). */
export function ThemesTab({ sites }: { sites: TooManyThemesSite[] }) {
  const [expanded, setExpanded] = useState<string | null>(null);
  // Thèmes cochés, par site.
  const [selected, setSelected] = useState<Record<string, Set<string>>>({});
  const [deleteState, setDeleteState] = useState<Record<string, DeleteState>>({});

  const handleBulkDelete = async (siteUrl: string) => {
    const slugs = Array.from(selected[siteUrl] ?? []);
    if (slugs.length === 0) return;
    const confirmed = window.confirm(
      `Supprimer définitivement ces ${slugs.length} thème(s) sur ce site ? Cette action est irréversible.`
    );
    if (!confirmed) return;

    for (const slug of slugs) {
      const key = `${siteUrl}::${slug}`;
      setDeleteState((prev) => ({ ...prev, [key]: "loading" }));
      try {
        await axios.post(`${API_URL}/delete-theme`, { url: siteUrl, theme_slug: slug });
        setDeleteState((prev) => ({ ...prev, [key]: "success" }));
      } catch {
        setDeleteState((prev) => ({ ...prev, [key]: "error" }));
      }
    }
  };

  return (
    <Card title={`Sites avec plus de 3 thèmes WordPress — ${sites.length}`}>
      {sites.length === 0 ? (
        <p className="text-sm" style={mutedText}>
          Aucun site avec un excès de thèmes.
        </p>
      ) : (
        <div className="space-y-1.5">
          {sites.map((site) => {
            const isExpanded = expanded === site.url;
            const deletableSlugs = site.themes.filter((t) => !t.is_active && !t.is_parent_of_active).map((t) => t.slug);
            const sel = selected[site.url] ?? new Set<string>();
            const allSelected = deletableSlugs.length > 0 && deletableSlugs.every((s) => sel.has(s));
            return (
              <div key={site.url} className="rounded overflow-hidden" style={{ background: "rgba(23,25,28,0.02)" }}>
                <div
                  className="flex items-center justify-between text-sm py-1.5 px-3 border-l-4 rounded-r"
                  style={{ borderColor: "#d97706", background: "rgba(217,119,6,0.04)" }}
                >
                  <a
                    href={site.url}
                    target="_blank"
                    rel="noreferrer"
                    className="font-medium hover:underline"
                    style={{ color: "var(--color-deep-teal)" }}
                  >
                    {site.client}
                  </a>
                  <button
                    onClick={() => setExpanded(isExpanded ? null : site.url)}
                    className="flex items-center gap-2 cursor-pointer"
                    style={{ color: "#d97706" }}
                  >
                    {site.themes_count} thèmes installés
                    <span style={{ color: "rgba(23,25,28,0.4)" }}>{isExpanded ? "▲" : "▼"}</span>
                  </button>
                </div>
                {isExpanded && (
                  <div className="px-3 pb-3 pt-2 space-y-1">
                    {deletableSlugs.length > 0 && (
                      <div className="flex items-center justify-between py-1.5">
                        <button
                          onClick={() => setSelected((prev) => toggleAllIn(prev, site.url, deletableSlugs))}
                          className="text-xs font-medium cursor-pointer hover:underline"
                          style={{ color: "var(--color-deep-teal)" }}
                        >
                          {allSelected ? "Tout désélectionner" : "Tout sélectionner"}
                        </button>
                        <button
                          onClick={() => handleBulkDelete(site.url)}
                          disabled={sel.size === 0}
                          className="px-3 py-1 rounded-full text-xs font-medium cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                          style={{ background: "rgba(220,38,38,0.1)", color: "#dc2626" }}
                        >
                          Supprimer la sélection ({sel.size})
                        </button>
                      </div>
                    )}
                    {site.themes.map((theme) => {
                      const key = `${site.url}::${theme.slug}`;
                      const state = deleteState[key];
                      const canDelete = !theme.is_active && !theme.is_parent_of_active;
                      return (
                        <label
                          key={key}
                          className="flex items-center gap-2 text-xs py-1.5 px-3 border-l-4 rounded-r"
                          style={{
                            color: "rgba(23,25,28,0.8)",
                            borderColor: theme.is_active ? "#10b981" : "rgba(23,25,28,0.15)",
                            background: theme.is_active ? "rgba(16,185,129,0.06)" : "rgba(255,255,255,0.6)",
                            cursor: canDelete ? "pointer" : "default",
                          }}
                        >
                          {canDelete && (
                            <input
                              type="checkbox"
                              checked={sel.has(theme.slug)}
                              onChange={() => setSelected((prev) => toggleIn(prev, site.url, theme.slug))}
                            />
                          )}
                          <span className="flex-1">
                            {theme.name} ({theme.version}){theme.is_active && " — actif"}
                            {theme.is_parent_of_active && " — parent du thème actif"}
                          </span>
                          {state && (
                            <span
                              style={{
                                color: state === "success" ? "#087A61" : state === "error" ? "#dc2626" : "rgba(23,25,28,0.5)",
                              }}
                            >
                              {state === "loading" ? "..." : state === "success" ? "✓ Supprimé" : "✗ Erreur"}
                            </span>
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
      )}
    </Card>
  );
}
