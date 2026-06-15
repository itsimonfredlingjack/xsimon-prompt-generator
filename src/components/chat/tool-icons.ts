import {
  Search,
  FileText,
  FilePen,
  Terminal,
  Globe,
  Database,
  Image as ImageIcon,
  FolderOpen,
  GitBranch,
  Mail,
  Calendar,
  Wrench,
  Code2,
  Hammer,
  Cloud,
  Download,
  Upload,
  Trash2,
  Pencil,
  Eye,
  Network,
  Cpu,
  Key,
  Lock,
  ListChecks,
  Bug,
  Play,
  Package,
  Bot,
  Sparkles,
  type LucideIcon,
} from "lucide-react";

// Map known tool names (or fragments) to a domain icon.
// Falls back to Wrench when nothing matches.
const ICON_MAP: Array<{ match: RegExp; icon: LucideIcon }> = [
  { match: /search|find|grep|lookup/i, icon: Search },
  { match: /read|view|cat|open|fetch_file/i, icon: FileText },
  { match: /write|edit|patch|replace/i, icon: FilePen },
  { match: /delete|remove|rm\b/i, icon: Trash2 },
  { match: /list|ls\b|dir|tree/i, icon: FolderOpen },
  { match: /rename|move|mv\b/i, icon: Pencil },
  { match: /exec|run|shell|bash|command|terminal/i, icon: Terminal },
  { match: /browser|navigate|page|url|fetch_website/i, icon: Globe },
  { match: /screenshot|image|render|photo|figure/i, icon: ImageIcon },
  { match: /sql|db|database|postgres|query|table/i, icon: Database },
  { match: /git|commit|branch|diff/i, icon: GitBranch },
  { match: /mail|email|smtp/i, icon: Mail },
  { match: /calendar|schedule|event/i, icon: Calendar },
  { match: /code|lsp|typecheck|lint/i, icon: Code2 },
  { match: /build|compile|bundle/i, icon: Hammer },
  { match: /deploy|cloud|edge/i, icon: Cloud },
  { match: /download/i, icon: Download },
  { match: /upload/i, icon: Upload },
  { match: /inspect|observe|trace|log/i, icon: Eye },
  { match: /network|http|api/i, icon: Network },
  { match: /cpu|process|perf/i, icon: Cpu },
  { match: /secret|key|token/i, icon: Key },
  { match: /auth|login|permission/i, icon: Lock },
  { match: /test|check|validate/i, icon: ListChecks },
  { match: /debug|error|bug/i, icon: Bug },
  { match: /play|start|launch/i, icon: Play },
  { match: /package|npm|bun|install/i, icon: Package },
  { match: /agent|spawn|sub/i, icon: Bot },
  { match: /llm|ai|gen|model/i, icon: Sparkles },
];

export function getToolIcon(name: string): LucideIcon {
  for (const { match, icon } of ICON_MAP) {
    if (match.test(name)) return icon;
  }
  return Wrench;
}

export function shortToolName(rawType: string): string {
  return rawType.replace(/^tool-/, "");
}

// Best-effort one-line preview of streaming/known input args.
export function previewInput(input: unknown): string {
  if (input == null) return "";
  if (typeof input === "string") return input.slice(0, 80);
  if (typeof input !== "object") return String(input);
  const entries = Object.entries(input as Record<string, unknown>);
  if (entries.length === 0) return "";
  const [k, v] = entries[0];
  let val: string;
  if (typeof v === "string") val = `"${v}"`;
  else if (v == null) val = "null";
  else if (typeof v === "object") val = Array.isArray(v) ? `[${v.length}]` : "{…}";
  else val = String(v);
  const s = `${k}: ${val}`;
  return s.length > 80 ? s.slice(0, 77) + "…" : s;
}
