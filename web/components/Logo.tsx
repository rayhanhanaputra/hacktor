"use client";

import { useId } from "react";

/** hacktor mark: a shield with a magnifier cut out of it ("audit for security").
 *  Single-color; the lens is negative space so it works on any background. */
export function LogoMark({ size = 28, color = "var(--accent)" }: { size?: number; color?: string }) {
  // unique mask id per instance: a shared id breaks when the first copy is display:none
  const id = `hacktor-lens-${useId().replace(/[^a-zA-Z0-9_-]/g, "")}`;
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true">
      <defs>
        <mask id={id}>
          <rect width="32" height="32" fill="#fff" />
          <circle cx="15" cy="14.5" r="5.2" fill="none" stroke="#000" strokeWidth="2.8" />
          <path d="M18.9 18.4 L23 22.5" stroke="#000" strokeWidth="3" strokeLinecap="round" />
        </mask>
      </defs>
      <path
        d="M16 2.2 26.6 6.1c.5.2.9.7.9 1.3v7.4c0 6.6-4.4 12.3-10.9 14.9-.4.2-.8.2-1.2 0C8.9 27.1 4.5 21.4 4.5 14.8V7.4c0-.6.4-1.1.9-1.3L16 2.2Z"
        fill={color}
        mask={`url(#${id})`}
      />
    </svg>
  );
}

export function Logo({ size = 28 }: { size?: number }) {
  return (
    <span style={{ display: "inline-flex", alignItems: "center", gap: 10 }}>
      <LogoMark size={size} />
      <span style={{ fontWeight: 700, fontSize: size * 0.72, letterSpacing: "-0.03em", color: "var(--text)" }}>hacktor</span>
    </span>
  );
}
