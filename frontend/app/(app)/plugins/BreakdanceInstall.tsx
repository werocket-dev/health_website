"use client";

import axios from "axios";
import { useEffect, useState } from "react";
import { errorDetail, useSiteJob, type Scope } from "@/lib/jobs";
import { API_URL, mutedText } from "@/lib/recap";

export type BreakdanceZip = {
  filename: string;
  size: number;
  sha256: string;
  version: string;
  uploaded_at: string;
};

export type BreakdanceSiteJob = {
  status: "pending" | "installing" | "installed" | "activating" | "done" | "error" | "skipped";
  stage?: "install" | "activation";
  message?: string;
  old_version?: string | null;
  new_version?: string | null;
};

export const BREAKDANCE_STATUS_LABEL: Record<BreakdanceSiteJob["status"], string> = {
  pending: "En attente",
  installing: "Installation…",
  installed: "Installé",
  activating: "Activation…",
  done: "✓ Installé et activé",
  error: "✗ Erreur",
  skipped: "⏭ Ignoré",
};

export const breakdanceJobColor = (job: BreakdanceSiteJob) =>
  job.status === "done" ? "#087A61" : job.status === "error" ? "#dc2626" : "rgba(23,25,28,0.55)";

export function formatSize(bytes: number): string {
  return `${(bytes / 1024 / 1024).toFixed(1)} Mo`;
}

/**
 * Installation de Breakdance (zip de la plateforme + clé de licence) sur les sites choisis.
 * Partagée par les onglets « Mettre à jour » (bouton sur un site en erreur) et « Licences Breakdance ».
 */
export function useBreakdanceInstall(onFinished: () => void, scope: Scope) {
  const [zip, setZip] = useState<BreakdanceZip | null>(null);
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [targets, setTargets] = useState<Set<string>>(new Set());
  const [showModal, setShowModal] = useState(false);
  const [licenseKey, setLicenseKey] = useState("");

  const job = useSiteJob<BreakdanceSiteJob, "breakdance">({
    kinds: ["breakdance"],
    noun: () => "l'installation",
    pollPath: (jobId) => `/breakdance/jobs/${jobId}`,
    onFinished, // recharge le récap avec les nouveaux statuts
  });

  useEffect(() => {
    axios
      .get<{ zip: BreakdanceZip | null }>(`${API_URL}/breakdance/zip`)
      .then(({ data }) => setZip(data.zip))
      .catch(() => {});
  }, []);

  const upload = async (file: File) => {
    setUploadError(null);
    setUploadProgress(0);
    try {
      // Corps brut (pas de multipart) vers la route dédiée, qui relaie le flux au backend.
      const { data } = await axios.post<BreakdanceZip>("/api/breakdance-upload", file, {
        headers: { "Content-Type": "application/octet-stream", "X-Filename": file.name },
        onUploadProgress: (e) => e.total && setUploadProgress(Math.round((e.loaded / e.total) * 100)),
      });
      setZip(data);
    } catch (e) {
      setUploadError(errorDetail(e, "Échec de l'upload"));
    } finally {
      setUploadProgress(null);
    }
  };

  const install = async () => {
    const urls = Array.from(targets);
    if (urls.length === 0 || !zip) return;
    setShowModal(false);
    const key = licenseKey.trim() || null;
    await job.start(
      "breakdance",
      "/breakdance/install-and-activate",
      { sites: urls.map((url) => ({ url, license_key: key })), scope },
      urls,
      () => setLicenseKey("") // gardée si le lancement est refusé
    );
  };

  return {
    zip,
    uploadProgress,
    uploadError,
    upload,
    targets,
    setTargets,
    showModal,
    setShowModal,
    licenseKey,
    setLicenseKey,
    install,
    job,
    /** Résultat par site du dernier job ({} s'il n'y en a pas). */
    sites: job.sites ?? {},
  };
}

export type BreakdanceInstall = ReturnType<typeof useBreakdanceInstall>;

/** Bouton d'upload du zip (input fichier caché dans un label). */
export function ZipPicker({ bd, label, className, style }: { bd: BreakdanceInstall; label: string; className: string; style: object }) {
  return (
    <label className={className} style={{ ...style, opacity: bd.uploadProgress !== null ? 0.5 : 1 }}>
      {label}
      <input
        type="file"
        accept=".zip"
        className="hidden"
        disabled={bd.uploadProgress !== null}
        onChange={(e) => {
          const f = e.target.files?.[0];
          e.target.value = "";
          if (f) bd.upload(f);
        }}
      />
    </label>
  );
}

/** Fenêtre de confirmation : zip utilisé, nombre de sites, clé de licence facultative. */
export function BreakdanceLicenseModal({ bd }: { bd: BreakdanceInstall }) {
  if (!bd.showModal) return null;
  const close = () => bd.setShowModal(false);
  return (
    <div className="fixed inset-0 flex items-center justify-center z-50" style={{ background: "rgba(23,25,28,0.4)" }} onClick={close}>
      <div
        className="rounded-2xl p-6 w-full max-w-sm space-y-4"
        style={{ background: "var(--color-white)" }}
        onClick={(e) => e.stopPropagation()}
      >
        <h3 className="text-sm font-semibold" style={{ color: "var(--color-ink)" }}>
          Installer la nouvelle version de Breakdance
        </h3>
        <div className="rounded-lg p-3 space-y-2 text-xs" style={{ background: "rgba(23,25,28,0.03)" }}>
          <p style={{ color: "var(--color-ink)" }}>
            {bd.zip ? `Zip : Breakdance v${bd.zip.version} — ${bd.zip.filename}` : "Aucun zip : choisis-en un pour continuer."}
          </p>
          <ZipPicker
            bd={bd}
            label={bd.uploadProgress !== null ? `Envoi… ${bd.uploadProgress}%` : bd.zip ? "Choisir un autre zip" : "Choisir un zip"}
            className="inline-block px-3 py-1 rounded-full font-medium cursor-pointer"
            style={{ background: "rgba(23,25,28,0.08)", color: "var(--color-ink)" }}
          />
          {bd.uploadError && <p style={{ color: "#dc2626" }}>{bd.uploadError}</p>}
        </div>
        <p className="text-xs" style={mutedText}>
          Le plugin Breakdance sera <strong>remplacé</strong> par ce zip sur {bd.targets.size} site(s) sélectionné(s), puis la
          clé ci-dessous sera appliquée. Sans clé, seule l&apos;installation est faite.
        </p>
        <input
          type="text"
          autoFocus
          placeholder="Clé de licence Breakdance (facultative)"
          value={bd.licenseKey}
          onChange={(e) => bd.setLicenseKey(e.target.value)}
          className="w-full px-3 py-2 rounded-lg border text-sm"
          style={{ borderColor: "rgba(23,25,28,0.15)", color: "var(--color-ink)" }}
        />
        <div className="flex justify-end gap-2">
          <button
            onClick={close}
            className="px-3 py-2 rounded-lg text-sm font-medium cursor-pointer disabled:opacity-50"
            style={{ background: "rgba(23,25,28,0.06)", color: "var(--color-ink)" }}
          >
            Annuler
          </button>
          <button
            onClick={bd.install}
            disabled={!bd.zip || bd.uploadProgress !== null}
            className="px-3 py-2 rounded-lg text-sm font-medium cursor-pointer disabled:opacity-50"
            style={{ background: "var(--color-ink)", color: "var(--color-white)" }}
          >
            Installer
          </button>
        </div>
      </div>
    </div>
  );
}
