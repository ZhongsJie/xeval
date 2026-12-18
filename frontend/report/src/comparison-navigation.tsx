import { useQuery } from "./data";
import { nameOf } from "./state";
import { Icon } from "./ui";

export function ComparisonRailContext({
  params,
  refresh,
  onClose,
}: {
  params: URLSearchParams;
  refresh: number;
  onClose: () => void;
}) {
  return (
    <div className="comparison-rail-context">
      <div className="rail-section">Selected batches</div>
      {(["baseline", "candidate"] as const).map((side, index) => (
        <RailSelection
          key={side}
          side={side}
          marker={index === 0 ? "A" : "B"}
          params={params}
          refresh={refresh}
          onClose={onClose}
        />
      ))}
      <p className="rail-comparison-help">
        Compare saved results across batches. Task definitions and measurement
        coverage stay visible alongside differences.
      </p>
      <nav
        className="rail-comparison-sections"
        aria-label="Comparison sections"
      >
        <a
          href="#comparison-summary"
          onClick={(e) => {
            e.preventDefault();
            onClose();
            requestAnimationFrame(() => {
              const target = document.getElementById("comparison-summary");
              target?.focus();
              target?.scrollIntoView();
            });
          }}
        >
          Batch summary <Icon name="chevron" size={13} />
        </a>
        <a
          href="#comparison-tasks"
          onClick={(e) => {
            e.preventDefault();
            onClose();
            requestAnimationFrame(() => {
              const target = document.getElementById("comparison-tasks");
              target?.focus();
              target?.scrollIntoView();
            });
          }}
        >
          Task comparison <Icon name="chevron" size={13} />
        </a>
      </nav>
    </div>
  );
}
function RailSelection({
  side,
  marker,
  params,
  refresh,
  onClose,
}: {
  side: "baseline" | "candidate";
  marker: string;
  params: URLSearchParams;
  refresh: number;
  onClose: () => void;
}) {
  const batch = params.get(side) || "";
  const query = useQuery(
    "report",
    { batch, projection: "compact" },
    refresh,
    !!batch,
  );
  const next = new URLSearchParams(params);
  next.set("picker", side);
  return (
    <a className="rail-selection" href={"#" + next} onClick={onClose}>
      <span className={`comparison-marker side-${marker.toLowerCase()}`}>
        {marker}
      </span>
      <span>
        <small>{side === "baseline" ? "Baseline" : "Candidate"}</small>
        <strong title={batch}>
          {query.data
            ? nameOf(query.data)
            : batch
              ? "Selected Batch"
              : "Choose a Batch"}
        </strong>
      </span>
      <Icon name="chevron" size={13} />
    </a>
  );
}
