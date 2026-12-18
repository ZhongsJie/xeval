import type { ButtonHTMLAttributes, ReactNode } from "react";
import type { PageInfo } from "./types";
import { useEffect, useRef, useState } from "react";
import { navigate } from "./data";
export function Icon({ name, size = 16 }: { name: string; size?: number }) {
  const paths: Record<string, string> = {
    search: "m21 21-5-5M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0",
    chevron: "m9 5 7 7-7 7",
    down: "m6 9 6 6 6-6",
    close: "m6 6 12 12M18 6 6 18",
    external: "M14 3h7v7m0-7L10 14M10 3H3v18h18v-7",
    columns: "M3 4h18v16H3zM9 4v16m6-16v16",
    filter: "M3 5h18M6 12h12M10 19h4",
    refresh:
      "M20 7v5h-5M4 17v-5h5M6 7a7 7 0 0 1 12-1l2 6M4 12l2 6a7 7 0 0 0 12-1",
    up: "m6 15 6-6 6 6",
    left: "m15 5-7 7 7 7",
    check: "m5 12 4 4L19 6",
    warning: "m12 3 10 18H2zM12 9v5m0 3v.1",
    panel: "M3 3h18v18H3zM9 3v18",
    trace: "M6 3v18m0-14h12m-6 5h6m-6 5h6",
    eye: "M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6-10-6-10-6Zm13 0a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z",
    download: "M12 3v12m-4-4 4 4 4-4M4 16v4h16v-4",
    copy: "M9 9h12v12H9zM15 9V3H3v12h6",
  };
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={paths[name] || paths.chevron} />
    </svg>
  );
}
export function Button({
  children,
  icon,
  className = "",
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { icon?: string }) {
  return (
    <button type="button" className={"button " + className} {...props}>
      {icon && <Icon name={icon} />}
      <span>{children}</span>
    </button>
  );
}
export function IconButton({
  label,
  icon,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { label: string; icon: string }) {
  return (
    <button
      type="button"
      className="icon-button"
      aria-label={label}
      title={label}
      {...props}
    >
      <Icon name={icon} />
    </button>
  );
}
export function ReportMetric({
  label,
  value,
  detail,
  failed = false,
  onClick,
}: {
  label: string;
  value: ReactNode;
  detail: ReactNode;
  failed?: boolean;
  onClick?: () => void;
}) {
  const Tag = onClick ? "button" : "div";
  return (
    <Tag className={failed ? "kpi failed" : "kpi"} onClick={onClick}>
      <span>{label}</span>
      <div>{value}</div>
      <small>{detail}</small>
    </Tag>
  );
}

export function Badge({
  value,
  label,
}: {
  value?: string | null;
  label?: string;
}) {
  const status = ["passed", "completed"].includes(value || "")
    ? "success"
    : ["failed", "error"].includes(value || "")
      ? "danger"
      : ["unknown", "indeterminate", "blocked"].includes(value || "")
        ? "warning"
        : "neutral";
  return (
    <span className={"badge " + status}>
      {label || value?.replaceAll("_", " ") || "Unknown"}
    </span>
  );
}
export function ErrorPanel({
  error,
  retry,
}: {
  error: unknown;
  retry?: () => void;
}) {
  return (
    <div className="error-panel" role="alert">
      <p>
        {error instanceof Error
          ? error.message
          : String(error || "Saved data unavailable.")}
      </p>
      {retry && (
        <Button onClick={retry} icon="refresh">
          Retry
        </Button>
      )}
    </div>
  );
}
export function Loading({ label = "Loading results…" }) {
  return (
    <div className="loading" role="status">
      <span className="skeleton" />
      <span className="skeleton short" />
      <p>{label}</p>
    </div>
  );
}
export function Pager({
  data,
  prefix,
  unit,
  onPage,
  compact = false,
}: {
  data?: PageInfo | null;
  prefix?: string;
  unit: string;
  onPage?: (offset: number, limit: number) => void;
  compact?: boolean;
}) {
  if (!data) return null;
  if (compact && data.offset === 0 && data.total <= data.limit) return null;
  const go = (offset: number, limit = data.limit) =>
    onPage
      ? onPage(offset, limit)
      : navigate({ [prefix + "_offset"]: offset, [prefix + "_limit"]: limit });
  return (
    <div className="pager">
      <label>
        Rows per page{" "}
        <select
          aria-label={unit + " rows per page"}
          value={data.limit}
          onChange={(e) => go(0, Number(e.currentTarget.value))}
        >
          {[...new Set([10, 20, 50, 100, data.limit])]
            .sort((a, b) => a - b)
            .map((n) => (
              <option key={n} value={n}>
                {n}
              </option>
            ))}
        </select>
      </label>
      <span>
        {data.total
          ? `${data.offset + 1}–${Math.min(data.offset + data.limit, data.total)} of ${data.total} ${unit}`
          : `0 ${unit}`}
      </span>
      <div className="page-actions">
        <IconButton
          label={"Previous " + unit + " page"}
          icon="left"
          disabled={!data.offset}
          onClick={() => go(Math.max(0, data.offset - data.limit))}
        />
        <span>
          {Math.floor(data.offset / data.limit) + 1} /{" "}
          {Math.max(1, Math.ceil(data.total / data.limit))}
        </span>
        <IconButton
          label={"Next " + unit + " page"}
          icon="chevron"
          disabled={data.offset + data.limit >= data.total}
          onClick={() => go(data.offset + data.limit)}
        />
      </div>
    </div>
  );
}
export function Popover({
  label,
  icon,
  children,
  className = "",
  onOpen,
}: {
  label: string;
  icon?: string;
  children: ReactNode | ((close: () => void) => ReactNode);
  className?: string;
  onOpen?: () => void;
}) {
  const [open, setOpen] = useState(false),
    root = useRef<HTMLDivElement>(null),
    trigger = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const dismiss = (e: PointerEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        setOpen(false);
        trigger.current?.focus();
      }
    };
    document.addEventListener("pointerdown", dismiss);
    root.current?.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("pointerdown", dismiss);
      root.current?.removeEventListener("keydown", key);
    };
  }, [open]);
  return (
    <div className={"popover-anchor " + className} ref={root}>
      <button
        type="button"
        ref={trigger}
        className="button"
        aria-expanded={open}
        onClick={() => {
          setOpen(!open);
          if (!open) onOpen?.();
        }}
      >
        {icon && <Icon name={icon} />}
        <span>{label}</span>
        <Icon name="down" size={12} />
      </button>
      {open && (
        <div className="popover">
          {typeof children === "function"
            ? children(() => {
                setOpen(false);
                trigger.current?.focus();
              })
            : children}
        </div>
      )}
    </div>
  );
}
