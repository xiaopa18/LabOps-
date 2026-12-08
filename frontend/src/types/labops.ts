export interface WorkspaceGroup {
  id: string;
  name: string;
  tags: string[];
  algorithmCount: number;
  datasetCount: number;
}

export interface AlgorithmVersion {
  id: string;
  parent: string | null;
  date: string;
  note: string;
  message: string;
  auto: boolean;
  workspace?: boolean;
  changedAt?: number;
  diffPatch?: string | null;
}

export interface AlgorithmItem {
  id: string;
  name: string;
  description: string;
  lang: 'C++' | 'Python';
  tags: string[];
  path: string;
  build: string;
  launch: string;
  versions: AlgorithmVersion[];
}

export interface DatasetTreeNode {
  name: string;
  folder: boolean;
  children: DatasetTreeNode[];
}

export interface DatasetItem {
  id: string;
  name: string;
  type: string;
  size: string;
  desc: string;
  tree: string;
  treeNodes?: DatasetTreeNode[] | null;
  loading: string;
  tags: string[];
  paths: Record<string, string>;
}

export interface NumaNodeTelemetry {
  id?: number;
  cpu: number;
  mem: number;
  cores: number;
  capacity: number;
  cpulist?: string;
}

export interface GpuMemoryTelemetry {
  used: number;
  capacity: number;
}

export interface DriveTelemetry {
  id: string;
  mount: string;
  media: string;
  used: number;
  capacity: number;
  busy: number;
  io: [number, number];
}

export interface ServerItem {
  id: string;
  title: string;
  ready: boolean;
  isMock?: boolean;
  host: string;
  probeInterval: number;
  cpuThreshold: number;
  gpuThreshold: number;
  lastProbeAt?: number | null;
  lastError?: string;
  gpu: string[];
  gpuBusy: number[];
  gpuMemory: GpuMemoryTelemetry[];
  gpuNuma: number[];
  gpuError?: string;
  disk: number;
  numa: NumaNodeTelemetry[];
  drives: DriveTelemetry[];
}

export interface DeviceBenchmarkResult {
  fp32?: number;
  fp16?: number;
  bw?: number;
  read?: number;
  write?: number;
  time: string;
}

export interface PairBenchmarkResult {
  bandwidth?: number;
  p2p?: boolean;
  read?: number;
  write?: number;
  time: string;
}

export interface InboxItem {
  id: string;
  type: 'version' | 'task';
  algo: string;
  folder?: string;
  filename?: string;
  title: string;
  file: string;
  revision: string;
  fileCount?: number;
  changedAt: number;
  when: string;
  summary?: string;
  tags: string[];
  workspace: boolean;
  version?: string;
  parent?: string;
  dataset?: string;
  dataset_name?: string;
  server?: string;
  gpu?: number;
  numaCount?: number;
  batchCount?: number;
  payload?: unknown;
  rawText?: string;
  parseError?: boolean;
}

export type DiffRow =
  | ['same', number, number, string]
  | ['plus', null, number, string]
  | ['minus', number, null, string]
  | ['gap', null, null, number];

export interface DiffFileEntry {
  path: string;
  status: 'added' | 'modified' | 'deleted' | 'uncompared';
  rows?: DiffRow[];
  added?: number;
  removed?: number;
  reason?: string;
}

export interface DiffResponse {
  files: DiffFileEntry[];
  totals: {
    added: number;
    removed: number;
    partial: boolean;
  };
  draftRevision?: string;
  parentRevision?: string;
}

export type RunState = '运行中' | '排队中' | '已完成' | '失败' | '已取消';

export interface RunRecord {
  id: string;
  algo: string;
  version: string;
  dataset: string;
  datasetLabel: string;
  datasetPath?: string;
  server: string;
  executedOn: string | null;
  state: RunState;
  auto?: boolean;
  timeout?: number | null;
  gpu: number;
  numaCount: number;
  numa: boolean;
  requestedNumaIds?: number[];
  numaIds: number[];
  gpuIds: number[];
  binding: string;
  config: Record<string, unknown>;
  outputPath: string;
  metrics: Record<string, number | string | boolean | null>;
  metricsDocument?: Record<string, unknown>;
  artifacts: Record<string, string>;
  resultCsv?: string;
  csvTruncated?: boolean;
  exitCode: number | null;
  elapsed: string;
  date: string;
  error?: string;
  buildLog?: string;
}

export interface CsvPageResponse {
  headers: string[];
  rows: string[][];
  totalRows: number;
  page: number;
  totalPages: number;
  truncated: boolean;
  outputPath?: string;
}

export interface ReportItem {
  path: string;
  name: string;
  tags: string[];
  desc: string;
  body: string;
  runs: string[];
  date: string;
}

export interface ModeState {
  active: boolean;
  limit: number;
  submitted: number;
  timeout: number;
  allowed: string[];
  numa: string[];
  gpu: string[];
  last: string;
}

export interface BootstrapResponse {
  isDemo?: boolean;
  workspaceLabel?: string;
  workspaces: WorkspaceGroup[];
  activeGroup: string;
  tags: string[];
  algorithms: AlgorithmItem[];
  datasets: DatasetItem[];
  servers: ServerItem[];
  deviceBenchmarks: Record<string, DeviceBenchmarkResult>;
  pairBenchmarks: Record<string, PairBenchmarkResult>;
  probeInterval: number;
  probeTime: string;
  inbox: InboxItem[];
  runs: RunRecord[];
  reports: ReportItem[];
  mode: ModeState;
  scannedAt: number;
}
