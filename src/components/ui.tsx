import { CSSProperties, ReactNode, useEffect, useState } from "react";
import {
  DialogButton,
  DialogControlsSection,
  DialogControlsSectionHeader,
  Field,
  Focusable,
  PanelSectionRow,
} from "@decky/ui";
import { C, TONE, Tone } from "../theme";
import { useArt } from "../art";

// ---------------------------------------------------------------------------
// Shared bits
// ---------------------------------------------------------------------------

/** Small rounded label: status, tier, count. */
export function Badge({ children, tone = "neutral" }: { children: ReactNode; tone?: Tone }) {
  const color = TONE[tone];
  return (
    <span
      style={{
        display: "inline-flex",
        alignItems: "center",
        fontSize: "10px",
        fontWeight: 700,
        letterSpacing: "0.4px",
        textTransform: "uppercase",
        color,
        background: `${color}1f`,
        border: `1px solid ${color}55`,
        borderRadius: "4px",
        padding: "1px 6px",
        lineHeight: "16px",
        whiteSpace: "nowrap",
      }}
    >
      {children}
    </span>
  );
}

/** An image that walks through `sources` until one loads; renders nothing if none do. */
export function Art({ sources, style }: { sources: (string | undefined)[]; style?: CSSProperties }) {
  const list = sources.filter(Boolean) as string[];
  const key = list.join("|");
  const [idx, setIdx] = useState(0);
  useEffect(() => setIdx(0), [key]);
  if (idx >= list.length) return null;
  return <img src={list[idx]} onError={() => setIdx((i) => i + 1)} style={style} />;
}

// ---------------------------------------------------------------------------
// Quick access menu (narrow panel)
// ---------------------------------------------------------------------------

/** A line of secondary text inside a QAM panel section. */
export function Note({ children, tone, mono }: { children: ReactNode; tone?: Tone; mono?: boolean }) {
  return (
    <PanelSectionRow>
      <div
        style={{
          fontSize: "12px",
          lineHeight: 1.45,
          color: tone ? TONE[tone] : C.muted,
          whiteSpace: "normal",
          wordBreak: mono ? "break-all" : "normal",
          fontFamily: mono ? "monospace" : undefined,
        }}
      >
        {children}
      </div>
    </PanelSectionRow>
  );
}

/** A coloured box with a title, a body and an optional action button. */
export function Banner({
  tone = "warn",
  title,
  children,
  action,
}: {
  tone?: Tone;
  title: ReactNode;
  children?: ReactNode;
  action?: { label: string; onClick: () => void; disabled?: boolean };
}) {
  const color = TONE[tone];
  return (
    <PanelSectionRow>
      <Focusable
        style={{
          background: `${color}14`,
          border: `1px solid ${color}44`,
          borderLeft: `3px solid ${color}`,
          borderRadius: "6px",
          padding: "10px 12px",
          display: "flex",
          flexDirection: "column",
          gap: "6px",
        }}
      >
        <div style={{ fontWeight: 600, fontSize: "13px", color }}>{title}</div>
        {children && <div style={{ fontSize: "12px", color: C.text, lineHeight: 1.45 }}>{children}</div>}
        {action && (
          <DialogButton
            style={{ minWidth: 0, padding: "6px 10px", fontSize: "12px" }}
            onClick={action.onClick}
            disabled={action.disabled}
          >
            {action.label}
          </DialogButton>
        )}
      </Focusable>
    </PanelSectionRow>
  );
}

/** Thin progress bar with an optional caption under it (QAM). */
export function Meter({ pct, caption, tone = "accent" }: { pct: number; caption?: ReactNode; tone?: Tone }) {
  return (
    <PanelSectionRow>
      <Bar pct={pct} caption={caption} tone={tone} />
    </PanelSectionRow>
  );
}

export function Bar({ pct, caption, tone = "accent" }: { pct: number; caption?: ReactNode; tone?: Tone }) {
  const width = Math.max(0, Math.min(100, pct));
  return (
    <div style={{ width: "100%" }}>
      <div style={{ height: "6px", background: C.surfaceHi, borderRadius: "3px", overflow: "hidden" }}>
        <div style={{ height: "100%", width: `${width}%`, background: TONE[tone], transition: "width 0.4s ease" }} />
      </div>
      {caption && (
        <div style={{ display: "flex", justifyContent: "space-between", fontSize: "12px", color: C.muted, marginTop: "4px" }}>
          {caption}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Full-screen pages (Steam settings look: label left, control right)
// ---------------------------------------------------------------------------

/** Page body inside a tab or sidebar page: scroll padding at the bottom. */
export function Page({ children }: { children: ReactNode }) {
  return <div style={{ paddingBottom: "32px" }}>{children}</div>;
}

export function Section({ title, children }: { title?: ReactNode; children: ReactNode }) {
  return (
    <DialogControlsSection>
      {title && <DialogControlsSectionHeader>{title}</DialogControlsSectionHeader>}
      {children}
    </DialogControlsSection>
  );
}

/** A labelled row with a compact button on the right. */
export function ActionRow({
  label,
  description,
  button,
  onClick,
  disabled,
  tone,
}: {
  label: ReactNode;
  description?: ReactNode;
  button: ReactNode;
  onClick: () => void;
  disabled?: boolean;
  tone?: "accent" | "danger";
}) {
  const style: CSSProperties = { minWidth: "220px" };
  if (tone === "danger" && !disabled) style.color = C.danger;
  if (tone === "accent" && !disabled) {
    style.background = C.accent;
    style.color = "#fff";
  }
  return (
    <Field label={label} description={description} childrenContainerWidth="fixed">
      <DialogButton style={style} onClick={onClick} disabled={disabled}>
        {button}
      </DialogButton>
    </Field>
  );
}

/**
 * A read-only row. Never focusable: a focus target without a highlight loses
 * the cursor, and LB/RB pressed there makes Steam slide the whole screen.
 * Keep info rows above the actions of a page, where scrolling reaches them.
 */
export function InfoRow({ label, description, children }: { label: ReactNode; description?: ReactNode; children?: ReactNode }) {
  return (
    <Field label={label} description={description} focusable={false}>
      {children}
    </Field>
  );
}

/** Wide game art card with the logo (or name) and badges over it. */
export function HeroHeader({
  appid,
  title,
  subtitle,
  badges,
}: {
  appid: number;
  title: string;
  subtitle?: ReactNode;
  badges?: ReactNode;
}) {
  const art = useArt(appid);
  const [logoOk, setLogoOk] = useState(true);
  useEffect(() => setLogoOk(true), [art?.logo]);
  const showLogo = !!art?.logo && logoOk;
  return (
    <div
      style={{
        position: "relative",
        height: "210px",
        borderRadius: "8px",
        overflow: "hidden",
        margin: "8px 0 16px",
        background: "linear-gradient(135deg, #1f2c3b 0%, #0e141b 100%)",
      }}
    >
      {art && (
        <Art
          sources={[art.hero, art.header]}
          style={{ position: "absolute", inset: 0, width: "100%", height: "100%", objectFit: "cover" }}
        />
      )}
      <div
        style={{
          position: "absolute",
          inset: 0,
          background: "linear-gradient(90deg, rgba(14,20,27,0.92) 0%, rgba(14,20,27,0.55) 45%, rgba(14,20,27,0) 75%)",
        }}
      />
      <div
        style={{
          position: "absolute",
          left: "28px",
          top: "20px",
          bottom: "20px",
          right: "40%",
          display: "flex",
          flexDirection: "column",
          justifyContent: "flex-end",
          gap: "8px",
        }}
      >
        {showLogo ? (
          <img
            src={art!.logo}
            alt={title}
            onError={() => setLogoOk(false)}
            style={{ maxHeight: "96px", maxWidth: "100%", objectFit: "contain", objectPosition: "left bottom", alignSelf: "flex-start" }}
          />
        ) : (
          <div style={{ fontSize: "28px", fontWeight: 700, color: "#fff", lineHeight: 1.15, textShadow: "0 2px 8px #000" }}>
            {title}
          </div>
        )}
        {subtitle && <div style={{ fontSize: "13px", color: C.text, opacity: 0.8 }}>{subtitle}</div>}
        {badges && <div style={{ display: "flex", gap: "6px", flexWrap: "wrap" }}>{badges}</div>}
      </div>
    </div>
  );
}

/**
 * Full-screen page that scrolls inside its own box. A page left to grow past
 * the screen makes Steam scroll its whole UI root when focus moves down, which
 * drags the top bar and the button legend out of place.
 */
export function ScrollPage({ children }: { children?: ReactNode }) {
  // Ends above Steam's button legend (~42px): with the box running under it,
  // the last row counts as "visible" and focus lands there without scrolling.
  return (
    <div style={{ marginTop: "40px", height: "calc(100% - 84px)", overflow: "clip" }}>
      <div style={{ height: "100%", overflowY: "auto", overflowX: "hidden", paddingBottom: "24px", boxSizing: "border-box" }}>
        {children}
      </div>
    </div>
  );
}
