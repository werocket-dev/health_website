"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";
import { formatAgo } from "@/lib/format";
import { useOperations } from "@/lib/operations";
import { setScope, useScope } from "@/lib/scope";
import type { Scope } from "@/lib/jobs";
import { Icon, type IconName } from "./icons";

const NAV: { href: string; label: string; icon: IconName }[] = [
  { href: "/", label: "Tableau de bord", icon: "dashboard" },
  { href: "/sites", label: "Sites", icon: "globe" },
  { href: "/actions", label: "Actions à mener", icon: "alertCircle" },
  { href: "/plugins", label: "Plugins", icon: "puzzle" },
  { href: "/entrainement", label: "Entraînement IA", icon: "images" },
];

const SCOPES: { value: Scope; label: string }[] = [
  { value: "parc", label: "Parc" },
  { value: "test", label: "Test" },
];

/**
 * Coquille de l'application : barre latérale (rubriques, sélecteur Parc / Test, déconnexion) et,
 * en mode Test, un bandeau permanent pour qu'on ne confonde jamais l'échantillon avec le parc.
 */
export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const scope = useScope();
  // Relu à chaque changement de page : suffisant pour savoir si les données sont fraîches.
  const operations = useOperations(scope, 1, pathname);

  const logout = () => {
    fetch("/api/logout", { method: "POST" }).finally(() => {
      window.location.href = "/login";
    });
  };

  return (
    <div className="flex h-screen" style={{ background: "var(--color-chalk)" }}>
      <aside className="flex flex-col w-[248px] shrink-0 px-4 py-6 gap-6" style={{ background: "var(--color-ink)" }}>
        <div className="px-2">
          <p className="text-base font-bold text-white">WeRocket</p>
          <p className="text-xs" style={{ color: "rgba(255,255,255,0.6)" }}>
            Santé des sites
          </p>
        </div>

        <div
          className="flex gap-[3px] p-[3px] rounded-lg"
          style={{ background: "rgba(255,255,255,0.08)" }}
          role="radiogroup"
          aria-label="Périmètre"
        >
          {SCOPES.map(({ value, label }) => {
            const active = scope === value;
            return (
              <button
                key={value}
                role="radio"
                aria-checked={active}
                onClick={() => setScope(value)}
                className="flex-1 py-1.5 rounded-md text-[13px] font-semibold cursor-pointer transition-colors"
                style={
                  active
                    ? { background: value === "test" ? "#F59E0B" : "#FFFFFF", color: "var(--color-ink)" }
                    : { color: "rgba(255,255,255,0.7)" }
                }
              >
                {label}
              </button>
            );
          })}
        </div>

        <nav className="flex flex-col gap-0.5">
          {NAV.map(({ href, label, icon }) => {
            const active = href === "/" ? pathname === "/" : pathname.startsWith(href);
            return (
              <Link
                key={href}
                href={href}
                aria-current={active ? "page" : undefined}
                className="flex items-center gap-2.5 px-2.5 py-2 rounded-lg text-sm transition-colors hover:bg-white/5"
                style={
                  active
                    ? { background: "rgba(255,255,255,0.1)", color: "#FFFFFF", fontWeight: 600 }
                    : { color: "rgba(255,255,255,0.8)" }
                }
              >
                <span style={{ color: active ? "var(--color-neon)" : "rgba(255,255,255,0.7)" }}>
                  <Icon name={icon} />
                </span>
                {label}
              </Link>
            );
          })}
        </nav>

        <div className="mt-auto px-2 space-y-3">
          {operations && (
            <p className="text-xs" style={{ color: "rgba(255,255,255,0.5)" }}>
              Dernière lecture : {operations.lastReadAt ? formatAgo(operations.lastReadAt, operations.at) : "aucune"}
            </p>
          )}
          <button
            onClick={logout}
            className="flex items-center gap-2 text-[13px] cursor-pointer hover:text-white transition-colors"
            style={{ color: "rgba(255,255,255,0.6)" }}
          >
            <Icon name="logout" size={16} />
            Se déconnecter
          </button>
        </div>
      </aside>

      <div className="flex flex-col flex-1 min-w-0">
        {scope === "test" && (
          <div
            className="flex items-center gap-2.5 px-10 py-2.5 text-[13px] font-medium border-b shrink-0"
            style={{ background: "#FEF3C7", borderColor: "#F59E0B", color: "#78350F" }}
          >
            <span style={{ color: "#B45309" }}>
              <Icon name="flask" size={16} />
            </span>
            Mode test : seuls les sites de l&apos;échantillon sont affichés. Les actions agissent quand même sur ces vrais sites.
          </div>
        )}
        <main className="flex-1 overflow-y-auto">{children}</main>
      </div>
    </div>
  );
}

/** Titre de page, avec sous-titre et actions à droite. */
export function PageHeading({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center gap-4">
      <div className="flex-1 min-w-0">
        <h1 className="text-[26px] font-bold" style={{ color: "var(--color-ink)" }}>
          {title}
        </h1>
        {subtitle && (
          <p className="text-[13px] mt-1" style={{ color: "#5C636B" }}>
            {subtitle}
          </p>
        )}
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </div>
  );
}
