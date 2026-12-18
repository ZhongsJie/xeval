import type { Grade } from "./types";
export interface Finding {
  key: string;
  grader: string;
  title: string;
  status: string;
  reason: string;
  references: string[];
  issue?: string | null;
}
export function findingsOf(
  data?: { result?: { grades?: Grade[] }; grades?: Grade[] } | null,
) {
  const findings: Finding[] = [];
  for (const grade of data?.result?.grades || data?.grades || []) {
    const checks = (grade.assertions || []).filter(
      (c) => c.status !== "passed",
    );
    if (checks.length)
      for (const [index, check] of checks.entries())
        findings.push({
          key: JSON.stringify([grade.grader_id, index]),
          grader: grade.grader_id,
          title: check.name || "Recorded check",
          status: check.status,
          reason:
            check.reason ||
            grade.reason ||
            grade.reason_preview ||
            "No explanation reported.",
          references: [...new Set(check.evidence_ids || [])],
          issue: grade.issue,
        });
    else if (grade.status !== "passed" || grade.issue)
      findings.push({
        key: grade.grader_id,
        grader: grade.grader_id,
        title: grade.issue ? "Assessment issue" : "Grader result",
        status: grade.status,
        reason:
          grade.reason ||
          grade.reason_preview ||
          grade.error ||
          "No explanation reported.",
        references: [],
        issue: grade.issue,
      });
  }
  return findings;
}
