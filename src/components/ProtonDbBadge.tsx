import { useEffect, useState } from "react";
import { PanelSectionRow } from "@decky/ui";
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

/** The game's ProtonDB tier, or a "no reports" note. */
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

  if (tier === null) return null;
  return (
    <PanelSectionRow>
      <div style={{ fontSize: "12px", color: "#8b929a" }}>
        ProtonDB:{" "}
        {tier ? (
          <span style={{
            color: "#0e141b", background: TIER_COLORS[tier] || "#8b929a",
            borderRadius: "3px", padding: "1px 6px", fontWeight: 600,
          }}>
            {t(`protondb_${tier}`)}
          </span>
        ) : t("protondbNoReports")}
      </div>
    </PanelSectionRow>
  );
}
