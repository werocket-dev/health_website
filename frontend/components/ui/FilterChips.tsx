import { BORDER, INK } from "@/lib/ui";

/** Filtres en pastilles avec compteur (pages Sites, Actions à mener, Entraînement IA). */
export function FilterChips<T extends string>({
  items,
  active,
  counts,
  onSelect,
}: {
  items: { id: T; label: string }[];
  active: T;
  counts: Partial<Record<T, number>>;
  onSelect: (id: T) => void;
}) {
  return (
    <>
      {items.map((f) => {
        const isActive = f.id === active;
        const count = counts[f.id] ?? 0;
        return (
          <button
            key={f.id}
            onClick={() => onSelect(f.id)}
            className="px-3 py-1.5 rounded-full text-[13px] font-medium cursor-pointer transition-colors border"
            style={
              isActive
                ? { background: INK, color: "#FFFFFF", borderColor: "transparent" }
                : { background: "#FFFFFF", color: count ? INK : "#9AA0A6", borderColor: BORDER }
            }
          >
            {f.label}
            <span className="ml-1.5 tabular-nums" style={{ opacity: 0.6 }}>
              {count}
            </span>
          </button>
        );
      })}
    </>
  );
}
