"use client";

import { Card } from "@/components/ui/Card";
import {
  BREAKDANCE_STATUS_LABEL,
  formatSize,
  ZipPicker,
  type BreakdanceInstall,
} from "./BreakdanceInstall";
import { mutedText, type BreakdanceLicenseSite } from "@/lib/recap";

/** Licences Breakdance à vérifier ou inactives : réinstallation du zip et application de la clé. */
export function BreakdanceTab({ sites, bd }: { sites: BreakdanceLicenseSite[]; bd: BreakdanceInstall }) {
  const { zip, job } = bd;
  const urls = sites.map((s) => s.url);
  const allSelected = urls.length > 0 && urls.every((u) => bd.targets.has(u));

  const toggle = (url: string) =>
    bd.setTargets((prev) => {
      const next = new Set(prev);
      if (next.has(url)) next.delete(url);
      else next.add(url);
      return next;
    });

  return (
    <Card title={`Licences Breakdance à vérifier ou inactives — ${sites.length}`}>
      {sites.length === 0 ? (
        <p className="text-sm" style={mutedText}>
          Aucune licence à vérifier ou inactive.
        </p>
      ) : (
        <>
          <div className="mb-3 p-3 rounded-lg border text-xs space-y-2" style={{ borderColor: "rgba(23,25,28,0.1)" }}>
            <div className="flex items-center justify-between gap-3">
              <span style={{ color: "var(--color-ink)" }}>
                {zip
                  ? `Zip actuel : Breakdance v${zip.version} — ${zip.filename} (${formatSize(zip.size)}, ${new Date(zip.uploaded_at).toLocaleDateString("fr-FR")})`
                  : "Aucun zip Breakdance uploadé"}
              </span>
              <ZipPicker
                bd={bd}
                label={zip ? "Remplacer le zip" : "Uploader le zip"}
                className="px-3 py-1 rounded-full font-medium cursor-pointer whitespace-nowrap"
                style={{ background: "rgba(23,25,28,0.06)", color: "var(--color-ink)" }}
              />
            </div>
            {bd.uploadProgress !== null && (
              <div className="h-1.5 rounded-full overflow-hidden" style={{ background: "rgba(23,25,28,0.08)" }}>
                <div className="h-full" style={{ width: `${bd.uploadProgress}%`, background: "var(--color-neon)" }} />
              </div>
            )}
            {bd.uploadError && <p style={{ color: "#dc2626" }}>{bd.uploadError}</p>}
            {job.error && <p style={{ color: "#dc2626" }}>{job.error}</p>}
            {job.abortReason && (
              <p style={{ color: "#b45309" }}>
                Installation arrêtée automatiquement : {job.abortReason}. Les sites restants sont marqués « Ignoré ».
              </p>
            )}
          </div>
          <div className="space-y-1">
            <div className="flex items-center justify-between py-1.5">
              <button
                onClick={() => bd.setTargets(new Set(allSelected ? [] : urls))}
                className="text-xs font-medium cursor-pointer hover:underline"
                style={{ color: "var(--color-deep-teal)" }}
              >
                {allSelected ? "Tout désélectionner" : "Tout sélectionner"}
              </button>
              <button
                onClick={() => bd.setShowModal(true)}
                disabled={bd.targets.size === 0 || !zip || job.running}
                className="px-3 py-1 rounded-full text-xs font-medium cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                style={{ background: "var(--color-neon)", color: "var(--color-ink)" }}
              >
                {job.running ? "Installation en cours…" : `Installer + activer sur la sélection (${bd.targets.size})`}
              </button>
            </div>
            {sites.map((site) => {
              const siteJob = bd.sites[site.url];
              const outdated = !!zip && !!site.plugin_version && site.plugin_version !== zip.version;
              return (
                <label
                  key={site.url}
                  className="flex items-center gap-2 text-xs py-1 px-2 rounded cursor-pointer"
                  style={{ background: "rgba(255,255,255,0.6)" }}
                >
                  <input type="checkbox" checked={bd.targets.has(site.url)} onChange={() => toggle(site.url)} />
                  <span className="flex-1" style={{ color: "var(--color-ink)" }}>
                    {site.client}
                  </span>
                  <span style={{ color: site.valid === false ? "#dc2626" : "rgba(23,25,28,0.5)" }}>
                    {site.valid === false ? "✗ Inactive" : "⚠ À vérifier"}
                  </span>
                  {site.plugin_version && (
                    <span style={{ color: outdated ? "#b45309" : "rgba(23,25,28,0.5)" }}>
                      v{site.plugin_version}
                      {outdated ? " (ancienne)" : ""}
                    </span>
                  )}
                  {siteJob && (
                    <span
                      title={siteJob.message}
                      style={{
                        color: siteJob.status === "done" ? "#087A61" : siteJob.status === "error" ? "#dc2626" : "rgba(23,25,28,0.5)",
                      }}
                    >
                      {BREAKDANCE_STATUS_LABEL[siteJob.status]}
                      {siteJob.status === "error" && siteJob.message ? ` — ${siteJob.message}` : ""}
                      {siteJob.status === "done" && siteJob.new_version ? ` (v${siteJob.new_version})` : ""}
                    </span>
                  )}
                </label>
              );
            })}
          </div>
        </>
      )}
    </Card>
  );
}
