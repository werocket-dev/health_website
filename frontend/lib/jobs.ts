import axios from "axios";
import { useEffect, useRef, useState } from "react";

export const API_URL = "/api/backend";

/** Données affichées : le parc entier, ou l'échantillon de l'onglet Test. */
export type Scope = "parc" | "test";

/** Message d'erreur renvoyé par le backend (champ `detail`), ou le texte de repli. */
export function errorDetail(e: unknown, fallback: string): string {
  const detail = axios.isAxiosError(e) ? e.response?.data?.detail : null;
  return typeof detail === "string" ? detail : fallback;
}

/**
 * Suit un job en arrière-plan (install, activation, désactivation, suppression, actualisation, Breakdance) : interroge
 * `jobPath` toutes les 3 s, appelle `onUpdate` à chaque réponse, rend la main quand le job est
 * fini. Une coupure passagère est tolérée ; un 404, un 401/403 ou une coupure qui dure sont
 * relancés pour ne pas boucler indéfiniment.
 *
 * Renvoie true si le job est fini, false si le suivi a été interrompu par `signal` (page quittée) :
 * le job, lui, continue sur le serveur. `firstDelay` à 0 pour reprendre un job déjà en cours.
 */
export async function pollJob<T extends { finished: boolean }>(
  jobPath: string,
  onUpdate: (job: T) => void,
  options: { signal?: AbortSignal; firstDelay?: number } = {}
): Promise<boolean> {
  const { signal, firstDelay = 3000 } = options;
  let failures = 0;
  let delay = firstDelay;
  for (;;) {
    if (delay > 0) await new Promise((r) => setTimeout(r, delay));
    delay = 3000;
    if (signal?.aborted) return false;
    try {
      const { data } = await axios.get<T>(`${API_URL}${jobPath}`);
      if (signal?.aborted) return false;
      failures = 0;
      onUpdate(data);
      if (data.finished) return true;
    } catch (e) {
      const status = axios.isAxiosError(e) ? e.response?.status : undefined;
      // Job perdu (404) ou session expirée (401/403) : inutile de réessayer ; une coupure
      // passagère est tolérée, mais pas indéfiniment (~1 min).
      if (status === 404 || status === 401 || status === 403 || ++failures >= 20) throw e;
    }
  }
}

/**
 * Signal annulé quand le composant est quitté, pour arrêter son sondage. On lit le signal au moment
 * de l'appel (`getSignal()`), pas au rendu : en développement React monte, démonte puis remonte.
 */
export function useJobSignal(): () => AbortSignal {
  const controller = useRef<AbortController | null>(null);
  useEffect(() => {
    controller.current = new AbortController();
    return () => controller.current?.abort();
  }, []);
  return () => (controller.current ??= new AbortController()).signal;
}

/**
 * À l'ouverture du composant, reprend le suivi d'un job déjà lancé (avant un changement de page ou
 * un rechargement) s'il est d'un des types demandés : `resume(jobId, kind)` est alors appelé.
 */
export function useResumeJob(kinds: string[], resume: (jobId: string, kind: string) => void) {
  const latest = useRef(resume);
  useEffect(() => {
    latest.current = resume;
  });
  const wanted = kinds.join(",");
  useEffect(() => {
    if (!wanted) return; // aucun type de job à reprendre
    let cancelled = false;
    axios
      .get<{ job_id: string | null; kind: string | null }>(`${API_URL}/jobs/current`)
      .then(({ data }) => {
        if (!cancelled && data.job_id && data.kind && wanted.split(",").includes(data.kind)) {
          latest.current(data.job_id, data.kind);
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [wanted]);
}

/** État d'un job site par site, tel que renvoyé par `/plugins/jobs/{id}` ou `/breakdance/jobs/{id}`. */
export type SiteJobStatus<S> = { finished: boolean; aborted_reason?: string | null; sites: Record<string, S> };

/**
 * Lancement et suivi d'un job site par site (installation, activation, désactivation, suppression, Breakdance) :
 * POST de lancement, sondage jusqu'à la fin, reprise automatique d'un job du même type déjà en cours
 * à l'ouverture du composant.
 *
 * `start` et le suivi renvoient true quand le job est terminé (false : lancement refusé, suivi
 * interrompu ou page quittée). `onFinished` est appelé à la fin du job, `onUpdate` à chaque réponse.
 */
export function useSiteJob<S extends { status: string }, K extends string>(options: {
  kinds: K[];
  onFinished?: () => void;
  onUpdate?: (status: SiteJobStatus<S> & Record<string, unknown>) => void;
  /** Libellé de l'action pour les messages d'erreur : « Échec du lancement de {noun} ». */
  noun: (kind: K) => string;
  /** Chemin de suivi du job (par défaut `/plugins/jobs/{id}`). */
  pollPath?: (jobId: string) => string;
  /** false : ne pas reprendre à l'ouverture un job déjà lancé (un autre composant s'en charge). */
  resume?: boolean;
}) {
  const [sites, setSites] = useState<Record<string, S> | null>(null);
  const [kind, setKind] = useState<K | null>(null);
  const [running, setRunning] = useState(false);
  const [finished, setFinished] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [abortReason, setAbortReason] = useState<string | null>(null);

  // Callbacks lus au moment de l'appel : le suivi dure plus longtemps qu'un rendu.
  const latest = useRef(options);
  useEffect(() => {
    latest.current = options;
  });
  const getSignal = useJobSignal();

  const follow = async (jobId: string, k: K, resumed = false): Promise<boolean> => {
    setRunning(true);
    setKind(k);
    try {
      const done = await pollJob<SiteJobStatus<S> & Record<string, unknown>>(
        latest.current.pollPath?.(jobId) ?? `/plugins/jobs/${jobId}`,
        (status) => {
          setSites(status.sites);
          setAbortReason(status.aborted_reason ?? null);
          latest.current.onUpdate?.(status);
        },
        { signal: getSignal(), firstDelay: resumed ? 0 : 3000 }
      );
      if (!done) return false;
      setFinished(true);
      latest.current.onFinished?.();
      return true;
    } catch (e) {
      setError(errorDetail(e, `Suivi de ${latest.current.noun(k)} interrompu`));
      return false;
    } finally {
      setRunning(false);
    }
  };

  /** `urls` : sites du job, affichés « En attente » le temps du lancement ; `body` est envoyé tel quel.
   *  `onLaunched` : appelé une fois le job accepté par le serveur (ex. vider un champ de clé de licence). */
  const start = async (
    k: K,
    launchPath: string,
    body: Record<string, unknown>,
    urls: string[],
    onLaunched?: () => void
  ): Promise<boolean> => {
    setError(null);
    setAbortReason(null);
    setFinished(false);
    setRunning(true);
    setKind(k);
    setSites(Object.fromEntries(urls.map((u) => [u, { status: "pending" } as S])));
    let jobId: string;
    try {
      const { data } = await axios.post<{ job_id: string }>(`${API_URL}${launchPath}`, body);
      jobId = data.job_id;
      onLaunched?.();
    } catch (e) {
      setError(errorDetail(e, `Échec du lancement de ${latest.current.noun(k)}`));
      setSites(null); // rien n'a été lancé : pas de lignes « En attente » qui ne bougeraient jamais
      setRunning(false);
      return false;
    }
    return follow(jobId, k);
  };

  useResumeJob(options.resume === false ? [] : options.kinds, (jobId, k) => void follow(jobId, k as K, true));

  return { sites, kind, running, finished, error, abortReason, start };
}
