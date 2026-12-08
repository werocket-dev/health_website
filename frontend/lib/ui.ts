// Palette des pages Tableau de bord, Sites et Plugins (une seule source, pour qu'elles ne divergent pas).

export const INK = "var(--color-ink)";
export const MUTED = "#5C636B";
export const GREY = "#8A9099";
export const BORDER = "rgba(23,25,28,0.08)";
export const RED = "#DC2626";
export const ORANGE = "#B45309";
export const GREEN = "#087A61";

/** Bouton secondaire : texte foncé, bordure grise, fond blanc. */
export const SECONDARY_OUTLINE = { color: INK, borderColor: "rgba(23,25,28,0.15)", background: "#FFFFFF" };

/** Bouton secondaire « danger » (suppression) : texte rouge, bordure rouge pâle, fond blanc. */
export const DANGER_OUTLINE = { color: RED, borderColor: "rgba(220,38,38,0.3)", background: "#FFFFFF" };

/** Couleur d'une classe IA calculée par le backend (pire score : à corriger, à vérifier, OK). */
export const IA_CLASSE_COLOR: Record<string, string> = { a_corriger: RED, a_verifier: ORANGE, ok: GREEN };
export const iaClasseColor = (classe: string | null | undefined) => (classe && IA_CLASSE_COLOR[classe]) || GREY;
