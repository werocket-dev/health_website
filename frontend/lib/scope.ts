"use client";

import { useSyncExternalStore } from "react";
import type { Scope } from "./jobs";

// Périmètre affiché par toutes les pages : le parc entier, ou l'échantillon de test.
// Gardé dans le navigateur (localStorage) pour survivre aux changements de page et aux rechargements.
const KEY = "werocket-scope";
const EVENT = "werocket-scope-change";
// Copie en mémoire : le choix reste appliqué même si le stockage est bloqué (navigation privée stricte…).
let memory: Scope = "parc";

function read(): Scope {
  try {
    const stored = window.localStorage.getItem(KEY);
    if (stored === "test" || stored === "parc") memory = stored;
  } catch {
    /* stockage illisible : on garde la copie en mémoire */
  }
  return memory;
}

function subscribe(onChange: () => void) {
  window.addEventListener(EVENT, onChange);
  window.addEventListener("storage", onChange); // changement fait dans un autre onglet
  return () => {
    window.removeEventListener(EVENT, onChange);
    window.removeEventListener("storage", onChange);
  };
}

export function setScope(scope: Scope) {
  memory = scope;
  try {
    window.localStorage.setItem(KEY, scope);
  } catch {
    /* le choix ne survivra pas au rechargement, mais s'applique tout de suite */
  }
  window.dispatchEvent(new Event(EVENT));
}

/** Périmètre courant. Côté serveur (pré-rendu), toujours « parc ». */
export function useScope(): Scope {
  return useSyncExternalStore(subscribe, read, () => "parc");
}
