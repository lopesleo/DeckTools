import { useEffect, useState } from "react";
import { getProtondbStatus } from "../api";
import { useT } from "../i18n";

const TIER_COLORS: Record<string, string> = {
  native: "#4caf50",
  platinum: "#b4c7dc",
  gold: "#cfb53b",
  silver: "#a6a6a6",
  bronze: "#cd7f32",
  borked: "#ff4444",
  pending: "#8b929a",
};

/** The game's ProtonDB tier as a badge; nothing when there are no reports. */
export function ProtonDbBadge({ appid }: { appid: number }) {
  const t = useT();
  const [tier, setTier] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    getProtondbStatus(appid).then((r) => {
      if (alive && r?.success) setTier(r.tier || "");
    });
    return () => { alive = false; };
  }, [appid]);

  if (!tier) return null;
  return (
    <span
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: "4px",
        fontSize: "10px",
        fontWeight: 700,
        letterSpacing: "0.4px",
        textTransform: "uppercase",
        color: "#0e141b",
        background: TIER_COLORS[tier] || "#8b929a",
        borderRadius: "4px",
        padding: "1px 6px",
        lineHeight: "18px",
      }}
    >
      ProtonDB · {t(`protondb_${tier}`)}
    </span>
  );
}
