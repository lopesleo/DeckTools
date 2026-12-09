import { DialogButton } from "@decky/ui";
import { CSSProperties, ReactNode } from "react";

interface FixCardProps {
  title: string;
  description: string;
  status?: string;
  statusColor?: string;
  applied?: boolean;
  appliedLabel?: string;
  disabled?: boolean;
  onClick?: () => void;
  children?: ReactNode;
}

const cardStyle: CSSProperties = {
  display: "flex",
  flexDirection: "column",
  alignItems: "stretch",
  gap: "6px",
  padding: "12px 14px",
  minWidth: 0,
  width: "100%",
  boxSizing: "border-box",
  textAlign: "left",
  borderRadius: "10px",
  background: "rgba(255,255,255,0.05)",
  border: "1px solid rgba(255,255,255,0.08)",
};

/** One action of the fixes screen: a focusable card with a short explanation. */
export function FixCard({
  title,
  description,
  status,
  statusColor = "#8b929a",
  applied,
  appliedLabel,
  disabled,
  onClick,
  children,
}: FixCardProps) {
  return (
    <div style={cardStyle}>
      <DialogButton
        onClick={onClick}
        disabled={disabled || !onClick}
        style={{ textAlign: "left", padding: "8px 10px", minWidth: 0 }}
      >
        <div style={{ display: "flex", justifyContent: "space-between", gap: "8px", alignItems: "baseline" }}>
          <span style={{ fontWeight: 600, fontSize: "14px" }}>{title}</span>
          {applied && (
            <span style={{ fontSize: "11px", color: "#5ba32b", whiteSpace: "nowrap" }}>✓ {appliedLabel}</span>
          )}
        </div>
        <div style={{ fontSize: "11px", opacity: 0.75, lineHeight: 1.35, marginTop: "4px", whiteSpace: "normal" }}>
          {description}
        </div>
        {status && (
          <div style={{ fontSize: "11px", color: statusColor, marginTop: "4px", whiteSpace: "normal" }}>{status}</div>
        )}
      </DialogButton>
      {children}
    </div>
  );
}
