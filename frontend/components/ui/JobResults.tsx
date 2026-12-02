type SiteResult = { status: string; message?: string; warning?: string };

const DANGER = "#dc2626";
const WARNING = "#b45309";
const mutedText = { color: "rgba(23,25,28,0.5)" };

const plural = (n: number, word: string) => `${n} ${word}${n > 1 ? "s" : ""}`;

/**
 * Erreur de lancement ou de suivi, arrêt du job par le garde-fou, puis résultat site par site
 * d'un job (compteur « X / N traités », puis bilan une fois le job terminé).
 */
export function JobResults<S extends SiteResult>({
  sites,
  finished,
  error,
  abortReason,
  title,
  clientOf,
  statusText,
}: {
  sites: Record<string, S> | null;
  finished: boolean;
  error: string | null;
  abortReason: string | null;
  /** Préfixe du compteur, ex. « Désactiver — Akismet ». */
  title?: string;
  clientOf: (url: string) => string;
  statusText: (site: S) => string;
}) {
  const entries = sites ? Object.entries(sites) : [];
  const okCount = entries.filter(([, j]) => j.status === "done").length;
  const errorCount = entries.filter(([, j]) => j.status === "error").length;
  const summary = finished
    ? `terminé, ${plural(okCount, "réussi")}, ${errorCount} en erreur.`
    : `${okCount + errorCount} / ${entries.length} traités…`;

  return (
    <>
      {error && (
        <p className="text-sm mt-3" style={{ color: DANGER }}>
          {error}
        </p>
      )}
      {abortReason && (
        <p className="text-sm mt-3" style={{ color: WARNING }}>
          Job arrêté : {abortReason}. Les sites restants ont été ignorés pour ne pas aggraver un blocage.
        </p>
      )}

      {entries.length > 0 && (
        <div className="mt-5">
          <p className="text-xs mb-2" style={mutedText}>
            {title ? `${title} : ${summary}` : summary.charAt(0).toUpperCase() + summary.slice(1)}
          </p>
          <div className="max-h-96 overflow-y-auto space-y-1">
            {entries.map(([url, j]) => (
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
    </>
  );
}
