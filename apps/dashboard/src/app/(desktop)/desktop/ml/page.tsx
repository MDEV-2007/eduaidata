"use client";

import { useQuery } from "@tanstack/react-query";
import { BrainCircuit } from "lucide-react";
import Link from "next/link";
import { DTable, DTd, PageHeader, Panel, Pill, QueryState, type Tone } from "@/components/desktop/kit";
import { api } from "@/lib/api";
import { POLL_MS, localTime } from "@/lib/desktop";
import { MODEL_TASK_LABEL, type ModelTask, type ModelVersion } from "@/lib/ml";
import { detailHref } from "@/lib/routes";
import { tr } from "@/lib/i18n";

/** The model tasks implemented in apps/api/src/eduintel/modules/ml (ModelTask). */
const CATALOG: { task: ModelTask; method: string; code: string; operations: string }[] = [
  {
    task: "performance_prediction",
    method: "scikit-learn regression (gradient boosting / random forest) on earlier-attempt features, temporal split",
    code: "modules/ml/performance.py",
    operations: tr("Train, review, deploy, predict"),
  },
  {
    task: "question_calibration",
    method: tr("Rasch 1PL item calibration, marginal maximum likelihood (EM)"),
    code: "modules/ml/irt.py",
    operations: tr("Train, review, deploy, item difficulty and fit"),
  },
];

function tone(status: string): Tone {
  if (["trained", "approved", "deployed"].includes(status)) return "ok";
  if (["queued", "training", "pending_review"].includes(status)) return "info";
  if (["failed", "rejected"].includes(status)) return "bad";
  if (status === "insufficient_data") return "warn";
  return "idle";
}

export default function MlStudioPage() {
  const versions = useQuery({
    queryKey: ["ml", "versions"],
    queryFn: () => api<ModelVersion[]>("/ml/versions"),
    refetchInterval: POLL_MS,
  });

  return (
    <>
      <PageHeader
        title={tr("ML Studio")}
        subtitle={tr("Models implemented in this repository and every trained version. Artifacts are stored in the object store and loaded only when a prediction needs them.")}
        actions={
          <Link href="/ml/" className="text-sm text-emerald-400 hover:underline">
            {tr("Train or review in the console")}
          </Link>
        }
      />
      <QueryState isPending={versions.isPending} error={versions.error} />
      <div className="space-y-4">
        {CATALOG.map((entry) => {
          const rows = (versions.data ?? [])
            .filter((v) => v.task === entry.task)
            .sort((a, b) => b.version - a.version);
          const deployed = rows.filter((v) => v.deployment_status === "deployed");
          return (
            <Panel
              key={entry.task}
              title={MODEL_TASK_LABEL[entry.task]}
              icon={<BrainCircuit className="size-3.5" />}
              action={
                <span className="flex gap-2">
                  <Pill tone={deployed.length ? "ok" : "idle"}>
                    {deployed.length ? `${deployed.length} deployed` : "not deployed"}
                  </Pill>
                  <Pill>{rows.length} versions</Pill>
                </span>
              }
            >
              <div className="mb-4 grid gap-1 text-sm text-zinc-400 md:grid-cols-3">
                <p>
                  <span className="text-zinc-500">{tr("Method ·")} </span>
                  {entry.method}
                </p>
                <p>
                  <span className="text-zinc-500">{tr("Code ·")} </span>
                  <span className="font-mono text-xs">{entry.code}</span>
                </p>
                <p>
                  <span className="text-zinc-500">{tr("Operations ·")} </span>
                  {entry.operations}
                </p>
              </div>
              {versions.data ? (
                <DTable
                  head={["Version", "Algorithm", "Training", "Review", "Deployment", "Artifact", "Training data", "Code", "Last run"]}
                  empty={rows.length === 0 ? tr("No version trained yet.") : undefined}
                >
                  {rows.map((v) => (
                    <tr key={v.id}>
                      <DTd>
                        <Link href={detailHref("/ml", v.id)} className="font-mono text-emerald-400 hover:underline">
                          v{v.version}
                        </Link>{" "}
                        {v.is_synthetic ? <Pill tone="info">{tr("synthetic")}</Pill> : null}
                      </DTd>
                      <DTd className="font-mono text-xs">{v.algorithm ?? "—"}</DTd>
                      <DTd>
                        <Pill tone={tone(v.training_status)}>{v.training_status.replace("_", " ")}</Pill>
                      </DTd>
                      <DTd>
                        <Pill tone={tone(v.approval_status)}>{v.approval_status.replace("_", " ")}</Pill>
                      </DTd>
                      <DTd>
                        <Pill tone={tone(v.deployment_status)}>{v.deployment_status.replace("_", " ")}</Pill>
                      </DTd>
                      <DTd className="font-mono text-xs">
                        {v.artifact_sha256 ? `object store · ${v.artifact_sha256.slice(0, 10)}…` : "—"}
                      </DTd>
                      <DTd>{v.training_dataset_version_ids.length} dataset version(s)</DTd>
                      <DTd className="font-mono text-xs">{v.code_version}</DTd>
                      <DTd>{localTime(v.finished_at ?? v.created_at)}</DTd>
                    </tr>
                  ))}
                </DTable>
              ) : null}
            </Panel>
          );
        })}
      </div>
    </>
  );
}
