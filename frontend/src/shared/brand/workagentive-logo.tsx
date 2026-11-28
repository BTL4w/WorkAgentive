import type { CSSProperties } from "react";

export function WorkAgentiveMark({
  size = 22,
  variant = "accent",
  decorative = true,
  className,
  style,
}: {
  size?: number;
  variant?: "accent" | "mono";
  decorative?: boolean;
  className?: string;
  style?: CSSProperties;
}) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 64 64"
      width={size}
      height={size}
      fill="none"
      aria-hidden={decorative ? true : undefined}
      role={decorative ? undefined : "img"}
      aria-label={decorative ? undefined : "WorkAgentive"}
      focusable="false"
      className={className}
      style={style}
    >
      <polygon points="6.2,18 14.6,18 17.19,25.2 8.79,25.2" fill="currentColor" fillOpacity={0.38} />
      <polygon points="10.09,28.8 18.49,28.8 21.08,36.0 12.68,36.0" fill="currentColor" fillOpacity={0.68} />
      <path
        d="M 13.98 39.6 H 20.42 L 28.4 20 H 36.8 L 43.54 36.56 L 39.8 48 L 32.6 30.31 L 25.4 48 H 17.0 Z"
        fill="currentColor"
      />
      <polygon
        points="39.8,48 48.2,48 60.0,12 51.6,12"
        fill={variant === "accent" ? "var(--accent, #7A86F5)" : "currentColor"}
      />
    </svg>
  );
}

export function WorkAgentiveWordmark({
  brand = "WorkAgentive",
  className = "assistant-brand-name",
}: {
  brand?: string;
  className?: string;
}) {
  return <span className={className}>{brand}</span>;
}
