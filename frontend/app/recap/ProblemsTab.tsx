import { Card } from "@/components/ui/Card";
import { mutedText, type RecapData } from "./recapData";

export type ProblemTab = "erreur" | "ia" | "php";

function scoreLabel(key: string): string {
  if (key === "accueil") return "Accueil";
  if (key === "contact") return "Contact";
  if (key === "mobile") return "Mobile";
  return key;
}

function SiteLink({ client, url }: { client: string; url: string }) {
  return (
    <a href={url} target="_blank" rel="noreferrer" className="font-medium hover:underline" style={{ color: "var(--color-deep-teal)" }}>
      {client}
    </a>
  );
}

/** Sites à problème : erreurs HTTP, score IA faible, PHP obsolète (affichage seul). */
export function ProblemsTab({
  data,
  problemTab,
  onProblemTab,
}: {
  data: RecapData;
  problemTab: ProblemTab;
  onProblemTab: (tab: ProblemTab) => void;
}) {
  return (
    <>
      <div className="flex flex-wrap gap-2">
        {([
          ["erreur", "Erreurs HTTP", data.http_erreur.length],
          ["ia", "Score IA faible", data.ia_faible.length],
          ["php", "PHP obsolète", data.php_obsolete.length],
        ] as [ProblemTab, string, number][]).map(([id, label, count]) => (
          <button
            key={id}
            onClick={() => onProblemTab(id)}
            className="px-3 py-1.5 rounded-lg text-xs font-medium cursor-pointer transition-colors"
            style={
              problemTab === id
                ? { background: "rgba(23,25,28,0.12)", color: "var(--color-ink)" }
                : { background: "transparent", color: "rgba(23,25,28,0.55)" }
            }
          >
            {label} <span style={{ opacity: 0.6 }}>{count}</span>
          </button>
        ))}
      </div>

      {problemTab === "erreur" && (
        <Card title={`Sites en erreur HTTP (accueil 4xx/5xx) — ${data.http_erreur.length}`}>
          <p className="text-xs mb-3" style={mutedText}>
            La capture est une page d&apos;erreur : le score IA n&apos;est pas pertinent, ces sites ne figurent donc pas dans la liste ci-dessous.
            403 = accès bloqué (pare-feu), 500 = erreur serveur ou erreur critique WordPress.
          </p>
          <div className="space-y-1.5">
            {data.http_erreur.map((site) => (
              <div
                key={site.url}
                className="flex items-center justify-between text-sm py-1.5 px-3 border-l-4 rounded-r"
                style={{ borderColor: "#d97706", background: "rgba(217,119,6,0.05)" }}
              >
                <SiteLink client={site.client} url={site.url} />
                <strong style={{ color: "#b45309" }}>HTTP {site.http_status}</strong>
              </div>
            ))}
          </div>
          {data.http_erreur.length === 0 && (
            <p className="text-sm" style={mutedText}>
              Aucun site en erreur HTTP.
            </p>
          )}
        </Card>
      )}

      {problemTab === "ia" && (
        <Card title={`Sites avec un score IA faible (< 70%) — ${data.ia_faible.length}`}>
          {data.ia_faible.length === 0 ? (
            <p className="text-sm" style={mutedText}>
              Aucun site en dessous de 70%.
            </p>
          ) : (
            <div className="space-y-1.5">
              {data.ia_faible.map((site) => (
                <div
                  key={site.url}
                  className="flex items-center justify-between text-sm py-1.5 px-3 border-l-4 rounded-r"
                  style={{ borderColor: "#dc2626", background: "rgba(220,38,38,0.04)" }}
                >
                  <SiteLink client={site.client} url={site.url} />
                  <div className="flex gap-3">
                    {Object.entries(site.scores).map(([key, score]) => (
                      <span key={key} style={{ color: "rgba(23,25,28,0.6)" }}>
                        {scoreLabel(key)} <strong style={{ color: "#dc2626" }}>{score}%</strong>
                      </span>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>
      )}

      {problemTab === "php" && (
        <Card title={`Sites sur une version PHP obsolète (< 8.1) — ${data.php_obsolete.length}`}>
          {data.php_obsolete.length === 0 ? (
            <p className="text-sm" style={mutedText}>
              Aucun site en PHP obsolète.
            </p>
          ) : (
            <div className="space-y-1.5">
              {data.php_obsolete.map((site) => (
                <div
                  key={site.url}
                  className="flex items-center justify-between text-sm py-1.5 px-3 border-l-4 rounded-r"
                  style={{ borderColor: "#dc2626", background: "rgba(220,38,38,0.04)" }}
                >
                  <SiteLink client={site.client} url={site.url} />
                  <span style={{ color: "#dc2626" }}>PHP {site.php_version}</span>
                </div>
              ))}
            </div>
          )}
        </Card>
      )}
    </>
  );
}
