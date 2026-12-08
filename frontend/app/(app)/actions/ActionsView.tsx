"use client";

import axios from "axios";
import Link from "next/link";
import { useState } from "react";
import { PageHeading } from "@/components/layout/AppShell";
import { API_URL, errorDetail, type Scope } from "@/lib/jobs";
import { formatDateTime, plural } from "@/lib/format";
import { useScopedFetch } from "@/lib/scopedFetch";
import { BORDER, GREEN, INK, MUTED, ORANGE, RED } from "@/lib/ui";
import { CAPTURE_LABEL, domainOf, type Capture } from "../sites/sitesData";

type Status = "a_traiter" | "ticket" | "resolue";

type Action = {
  id: string;
  scope: string;
  url: string;
  client: string | null;
  status: Status;
  created_at: string;
  verdict_at: string | null;
  scores: Partial<Record<Capture, number>>;
  flagged: Capture[];
  labels: string[]; // « broken/exemple.fr_contact_20261208-133716.png »
  ticket: { subject: string; message: string } | null; // proposé tant que le ticket n'est pas parti
  ticket_sent_at?: string;
  ticket_subject?: string;
  ticket_message?: string;
  resolved_at?: string;
};

type ActionsResponse = { actions: Action[]; ticket_configured: boolean };

const FILTERS: { id: Status; label: string }[] = [
  { id: "a_traiter", label: "À traiter" },
  { id: "ticket", label: "Ticket envoyé" },
  { id: "resolue", label: "Résolues" },
];

const labelUrl = (label: string) => `${API_URL}/ia-labels/image/${label.split("/").map(encodeURIComponent).join("/")}`;

function TicketComposer({ action, onSent, onCancel }: { action: Action; onSent: () => void; onCancel: () => void }) {
  const [message, setMessage] = useState(action.ticket?.message ?? "");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const send = async () => {
    setSending(true);
    setError(null);
    try {
      await axios.post(`${API_URL}/actions/${action.id}/ticket`, { message });
      onSent();
    } catch (e) {
      setError(errorDetail(e, "Ticket non envoyé"));
      setSending(false);
    }
  };

  return (
    <div className="mt-4 rounded-lg border p-4 space-y-3" style={{ borderColor: BORDER, background: "rgba(23,25,28,0.02)" }}>
      <div className="text-xs space-y-1" style={{ color: MUTED }}>
        <p>
          <span className="font-semibold">À :</span> la cheffe de projet (adresse réglée dans le backend, TICKET_MAIL_TO)
        </p>
        <p>
          <span className="font-semibold">Objet :</span> <span style={{ color: INK }}>{action.ticket?.subject}</span>
        </p>
        <p>
          <span className="font-semibold">Pièces jointes :</span> {plural(action.labels.length, "capture")}
        </p>
      </div>
      <textarea
        value={message}
        onChange={(e) => setMessage(e.target.value)}
        rows={9}
        maxLength={5000}
        className="w-full rounded-lg border px-3 py-2 text-sm"
        style={{ borderColor: "rgba(23,25,28,0.15)", background: "#FFFFFF", color: INK }}
      />
      {error && <p className="text-xs" style={{ color: RED }}>{error}</p>}
      <div className="flex gap-2">
        <button
          onClick={send}
          disabled={sending || !message.trim()}
          className="px-3.5 py-2 rounded-lg text-sm font-semibold cursor-pointer disabled:opacity-50"
          style={{ background: INK, color: "#FFFFFF" }}
        >
          {sending ? "Envoi…" : "Envoyer le ticket"}
        </button>
        <button
          onClick={onCancel}
          disabled={sending}
          className="px-3.5 py-2 rounded-lg text-sm font-semibold border cursor-pointer disabled:opacity-50"
          style={{ background: "#FFFFFF", borderColor: "rgba(23,25,28,0.15)", color: INK }}
        >
          Annuler
        </button>
      </div>
    </div>
  );
}

function ActionCard({ action, ticketConfigured, onChanged }: { action: Action; ticketConfigured: boolean; onChanged: () => void }) {
  const [composing, setComposing] = useState(false);
  const [resolving, setResolving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const resolve = async () => {
    setResolving(true);
    setError(null);
    try {
      await axios.post(`${API_URL}/actions/${action.id}/resolve`);
      onChanged();
    } catch (e) {
      setError(errorDetail(e, "Action non mise à jour"));
      setResolving(false);
    }
  };

  return (
    <li className="rounded-xl border p-5" style={{ background: "#FFFFFF", borderColor: BORDER }}>
      <div className="flex flex-wrap items-start gap-4">
        <div className="flex-1 min-w-0">
          <p className="text-base font-bold" style={{ color: INK }}>
            {action.client || domainOf(action.url)}
          </p>
          <a href={action.url} target="_blank" rel="noopener noreferrer" className="text-[13px] hover:underline" style={{ color: MUTED }}>
            {domainOf(action.url)} ↗
          </a>
          <p className="text-xs mt-1.5" style={{ color: MUTED }}>
            Confirmé cassé le {formatDateTime(action.verdict_at ?? action.created_at)} ·{" "}
            {action.flagged.map((c) => `${CAPTURE_LABEL[c]} ${action.scores[c] ?? "—"} %`).join(" · ")}
          </p>
        </div>
        <div className="flex items-center gap-2">
          {action.status === "a_traiter" && !composing && (
            <button
              onClick={() => setComposing(true)}
              disabled={!ticketConfigured}
              title={ticketConfigured ? undefined : "Envoi non configuré (TICKET_MAIL_TO)"}
              className="px-3.5 py-2 rounded-lg text-sm font-semibold cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
              style={{ background: RED, color: "#FFFFFF" }}
            >
              Préparer le ticket
            </button>
          )}
          {action.status === "ticket" && (
            <>
              <span className="text-sm font-semibold" style={{ color: ORANGE }}>
                Ticket envoyé le {formatDateTime(action.ticket_sent_at)}
              </span>
              <button
                onClick={resolve}
                disabled={resolving}
                className="px-3 py-1.5 rounded-lg text-xs font-semibold border cursor-pointer disabled:opacity-50"
                style={{ background: "#FFFFFF", borderColor: "rgba(23,25,28,0.15)", color: INK }}
              >
                Marquer comme résolu
              </button>
            </>
          )}
          {action.status === "resolue" && (
            <span className="text-sm font-semibold" style={{ color: GREEN }}>
              ✓ Résolu le {formatDateTime(action.resolved_at)}
            </span>
          )}
        </div>
      </div>

      {action.labels.length > 0 && (
        <div className="flex gap-3 mt-4">
          {action.labels.map((label) => (
            <a key={label} href={labelUrl(label)} target="_blank" rel="noopener noreferrer" className="block w-28 shrink-0">
              {/* eslint-disable-next-line @next/next/no-img-element -- capture servie par le backend via le proxy authentifié */}
              <img src={labelUrl(label)} alt="Capture signalée" className="w-28 h-36 object-cover object-top rounded-md border" style={{ borderColor: BORDER }} loading="lazy" />
            </a>
          ))}
        </div>
      )}

      {action.status === "ticket" && action.ticket_message && (
        <details className="mt-3 text-xs" style={{ color: MUTED }}>
          <summary className="cursor-pointer">Message envoyé</summary>
          <p className="mt-2 whitespace-pre-line" style={{ color: INK }}>
            {action.ticket_message}
          </p>
        </details>
      )}

      {composing && <TicketComposer action={action} onSent={onChanged} onCancel={() => setComposing(false)} />}
      {error && <p className="text-xs mt-2" style={{ color: RED }}>{error}</p>}
    </li>
  );
}

/**
 * Actions à mener : les sites confirmés « bien cassés » depuis leur fiche. On prépare un ticket (mail à la
 * cheffe de projet, captures en pièces jointes), puis on marque l'action résolue une fois le site réparé.
 */
export function ActionsView({ scope }: { scope: Scope }) {
  const [reloadKey, setReloadKey] = useState(0);
  const [filter, setFilter] = useState<Status>("a_traiter");
  const { data, loading, error } = useScopedFetch<ActionsResponse>("/actions", scope, reloadKey, "Impossible de charger les actions");
  const reload = () => setReloadKey((k) => k + 1);

  const all = data?.actions ?? [];
  const count = (s: Status) => all.filter((a) => a.status === s).length;
  const visible = all.filter((a) => a.status === filter);

  return (
    <div className="px-8 py-7">
      <div className="space-y-5">
        <PageHeading
          title="Actions à mener"
          subtitle={data ? `${plural(count("a_traiter"), "site")} à traiter · ${plural(count("ticket"), "ticket")} en cours` : undefined}
        />

        {data && !data.ticket_configured && (
          <p className="rounded-lg px-4 py-3 text-[13px]" style={{ background: "#FEF3C7", color: "#78350F" }}>
            L&apos;envoi des tickets n&apos;est pas configuré : ajoute <code>TICKET_MAIL_TO</code> (adresse de la cheffe de projet) dans le .env du
            backend, à côté de la configuration Brevo.
          </p>
        )}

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

        {loading && !data ? (
          <p className="py-10 text-center text-sm" style={{ color: MUTED }}>
            Chargement…
          </p>
        ) : visible.length === 0 ? (
          <div className="rounded-xl border px-5 py-10 text-center text-sm" style={{ background: "#FFFFFF", borderColor: BORDER, color: MUTED }}>
            {filter === "a_traiter" ? (
              <>
                Rien à traiter. Un site arrive ici quand tu cliques sur « Le site est bien cassé » dans sa fiche (
                <Link href="/sites" className="underline">
                  page Sites
                </Link>
                ).
              </>
            ) : (
              "Aucune action ici."
            )}
          </div>
        ) : (
          <ul className="space-y-3">
            {visible.map((a) => (
              <ActionCard key={a.id} action={a} ticketConfigured={Boolean(data?.ticket_configured)} onChanged={reload} />
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
