export type Json = string | number | boolean | null | { [key: string]: Json | undefined } | Json[];

export type BugSeverity = "critical" | "high" | "medium" | "low";
export type BugStatus =
  | "new"
  | "open"
  | "assigned"
  | "in_progress"
  | "testing"
  | "resolved"
  | "closed"
  | "wont_fix";

export type Tables<T extends keyof DatabaseTables> = DatabaseTables[T];
export type Enums<T extends keyof DatabaseEnums> = DatabaseEnums[T];

export type DatabaseEnums = {
  bug_severity: BugSeverity;
  bug_status: BugStatus;
  app_role: "admin" | "user" | "member";
};

export type DatabaseTables = {
  bugs: {
    id: string;
    tracking_id: string;
    title: string;
    description: string;
    status: BugStatus;
    severity: BugSeverity;
    reporter_id: string;
    assignee_id: string | null;
    project_id: string | null;
    environment: string | null;
    expected_behavior: string | null;
    actual_behavior: string | null;
    steps_to_reproduce: string | null;
    sla_deadline: string | null;
    created_at: string;
    updated_at: string;
  };
  profiles: {
    id: string;
    user_id: string;
    full_name: string;
    job_title: string | null;
    avatar_url: string | null;
    created_at: string;
    updated_at: string;
  };
  comments: {
    id: string;
    bug_id: string;
    user_id: string;
    content: string;
    created_at: string;
    updated_at: string;
  };
};

export const Constants = {
  public: {
    Enums: {
      bug_severity: ["critical", "high", "medium", "low"] as const,
      bug_status: ["new", "open", "assigned", "in_progress", "testing", "resolved", "closed", "wont_fix"] as const,
    },
  },
};
