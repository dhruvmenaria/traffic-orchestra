"use client";

import { useId, type ReactNode } from "react";

export function cx(...c: (string | false | null | undefined)[]) {
  return c.filter(Boolean).join(" ");
}

export function Panel({ title, step, aside, children, className }: {
  title: string; step?: number; aside?: ReactNode; children: ReactNode; className?: string;
}) {
  return (
    <section className={cx("rounded-2xl border border-ink-600/70 bg-ink-800/80 p-4", className)} aria-label={title}>
      <header className="mb-3 flex items-center gap-2">
        {step !== undefined && (
          <span className="grid h-5 w-5 place-items-center rounded-full bg-ink-600 text-[11px] font-semibold text-ink-200 tabular">
            {step}
          </span>
        )}
        <h2 className="text-[13px] font-semibold uppercase tracking-[0.08em] text-ink-200">{title}</h2>
        {aside && <div className="ml-auto">{aside}</div>}
      </header>
      {children}
    </section>
  );
}

export function Button({ children, onClick, variant = "secondary", disabled, type = "button", className, title, ariaLabel }: {
  children: ReactNode; onClick?: () => void; variant?: "primary" | "secondary" | "ghost" | "danger";
  disabled?: boolean; type?: "button" | "submit"; className?: string; title?: string; ariaLabel?: string;
}) {
  const styles = {
    primary: "bg-cyan text-ink-950 hover:bg-cyan/90 disabled:bg-ink-600 disabled:text-ink-300",
    secondary: "bg-ink-700 text-ink-100 hover:bg-ink-600 border border-ink-600 disabled:text-ink-400",
    ghost: "text-ink-200 hover:bg-ink-700 hover:text-ink-100 disabled:text-ink-500",
    danger: "bg-danger/10 text-danger border border-danger/40 hover:bg-danger/20",
  }[variant];
  return (
    <button type={type} onClick={onClick} disabled={disabled} title={title} aria-label={ariaLabel}
      className={cx("inline-flex items-center justify-center gap-2 rounded-lg px-3 py-2 text-sm font-medium transition-colors disabled:cursor-not-allowed", styles, className)}>
      {children}
    </button>
  );
}

export function Toggle({ label, checked, onChange, hint, colour }: {
  label: string; checked: boolean; onChange: (v: boolean) => void; hint?: string; colour?: string;
}) {
  const id = useId();
  return (
    <label htmlFor={id} className="flex cursor-pointer items-center justify-between gap-3 py-1 text-sm text-ink-200" title={hint}>
      <span className="flex items-center gap-2">
        {colour && <span className="h-2 w-2 rounded-full" style={{ background: colour }} aria-hidden />}
        {label}
      </span>
      <span className="relative inline-flex">
        <input id={id} type="checkbox" role="switch" checked={checked} onChange={(e) => onChange(e.target.checked)}
          className="peer sr-only" />
        <span className="h-5 w-9 rounded-full bg-ink-600 transition-colors peer-checked:bg-cyan/80 peer-focus-visible:outline peer-focus-visible:outline-2 peer-focus-visible:outline-cyan" />
        <span className="pointer-events-none absolute left-0.5 top-0.5 h-4 w-4 rounded-full bg-ink-100 transition-transform peer-checked:translate-x-4" />
      </span>
    </label>
  );
}

export function Field({ label, children, hint, htmlFor }: { label: string; children: ReactNode; hint?: string; htmlFor?: string }) {
  return (
    <div className="space-y-1">
      <div className="flex items-baseline justify-between gap-2">
        {htmlFor ? (
          <label htmlFor={htmlFor} className="text-xs font-medium text-ink-300">{label}</label>
        ) : (
          <span className="text-xs font-medium text-ink-300">{label}</span>
        )}
        {hint && <span className="text-[11px] text-ink-400">{hint}</span>}
      </div>
      {children}
    </div>
  );
}

export function Slider({ label, value, min, max, step, onChange, format, hint }: {
  label: string; value: number; min: number; max: number; step: number; onChange: (v: number) => void;
  format?: (v: number) => string; hint?: string;
}) {
  const id = useId();
  return (
    <div className="space-y-1">
      <div className="flex items-baseline justify-between">
        <label htmlFor={id} className="text-xs font-medium text-ink-300">{label}</label>
        <span className="text-xs text-ink-100 tabular">{format ? format(value) : value}</span>
      </div>
      <input id={id} type="range" min={min} max={max} step={step} value={value}
        onChange={(e) => onChange(Number(e.target.value))} className="w-full" />
      {hint && <p className="text-[11px] leading-snug text-ink-400">{hint}</p>}
    </div>
  );
}

export function Segmented<T extends string | number>({ label, value, options, onChange }: {
  label: string; value: T; options: { value: T; label: string; hint?: string }[]; onChange: (v: T) => void;
}) {
  return (
    <div role="radiogroup" aria-label={label} className="flex rounded-lg border border-ink-600 bg-ink-850 p-0.5">
      {options.map((o) => (
        <button key={String(o.value)} type="button" role="radio" aria-checked={o.value === value} title={o.hint}
          onClick={() => onChange(o.value)}
          className={cx("flex-1 whitespace-nowrap rounded-md px-2.5 py-1.5 text-xs font-medium transition-colors",
            o.value === value ? "bg-ink-600 text-ink-100" : "text-ink-300 hover:text-ink-100")}>
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function Stat({ label, value, colour, sub }: { label: string; value: ReactNode; colour?: string; sub?: ReactNode }) {
  return (
    <div className="min-w-0">
      <div className="text-[11px] font-semibold uppercase tracking-[0.08em]" style={{ color: colour ?? "var(--color-ink-300)" }}>
        {label}
      </div>
      <div className="text-3xl font-semibold leading-tight text-ink-100 tabular">{value}</div>
      {sub && <div className="truncate text-xs text-ink-300">{sub}</div>}
    </div>
  );
}

export function Spinner({ className }: { className?: string }) {
  return (
    <svg className={cx("h-4 w-4 animate-spin text-current", className)} viewBox="0 0 24 24" fill="none" aria-hidden>
      <circle cx="12" cy="12" r="9" stroke="currentColor" strokeOpacity="0.25" strokeWidth="3" />
      <path d="M21 12a9 9 0 0 0-9-9" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
    </svg>
  );
}
