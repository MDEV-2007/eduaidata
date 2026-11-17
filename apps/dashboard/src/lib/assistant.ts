/** Education Analytics Assistant API types (apps/api modules/assistant). */

export type FactKind = "measured" | "estimate" | "prediction";
export type Cell = string | number | null;

export interface Fact {
  metric: string;
  label: string;
  value: number | string | string[] | number[] | null;
  kind: FactKind;
  n: number | null;
  unit: string;
}

export interface ChartSpec {
  type: "bar" | "line";
  x: string[];
  series: { name: string; data: (number | null)[] }[];
  reference?: number;
}

export interface AssistantAnswer {
  intent: string;
  answered: boolean;
  summary: string;
  facts: Fact[];
  table: { columns: string[]; rows: Cell[][]; total_rows: number } | null;
  chart: ChartSpec | null;
  caveats: string[];
  explanation: string | null;
  explanation_source: "template" | "llm";
}

export interface AskResponse {
  question_intent: string;
  confidence?: number;
  plan?: { operations: string[]; metrics: string[]; granularity: string; filters: Record<string, string> };
  dataset_version: number | null;
  synthetic?: boolean;
  k_threshold?: number;
  ignored_filters?: string[];
  answer: AssistantAnswer | null;
  message?: string;
}

export interface Capability {
  intent: string;
  description: string;
  examples: string[];
  metrics: string[];
  answerable: boolean;
}
