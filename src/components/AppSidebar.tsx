import {
  LayoutDashboard,
  Plus,
  Bug,
  BarChart3,
  Settings,
  LogOut,
  MessageSquare,
  Brain,
  FolderOpen,
  Network,
  ShieldAlert,
} from "lucide-react";
import { StackedLogo } from "./StackedLogo";
import { Link, useLocation } from "react-router-dom";
import { cn } from "@/lib/utils";
import { useAuth } from "@/contexts/AuthContext";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";

export const agentNavItems = [
  { icon: MessageSquare, label: "Chat", path: "/" },
  { icon: Brain, label: "Memory", path: "/memory" },
  { icon: FolderOpen, label: "Watchers", path: "/watchers" },
  { icon: Network, label: "APIs", path: "/apis" },
  { icon: ShieldAlert, label: "Audit", path: "/audit" },
];

export const triageNavItems = [
  { icon: LayoutDashboard, label: "Dashboard", path: "/dashboard" },
  { icon: Plus, label: "Report Bug", path: "/bugs/new" },
  { icon: Bug, label: "All Bugs", path: "/bugs" },
  { icon: BarChart3, label: "Analytics", path: "/analytics" },
  { icon: Settings, label: "Settings", path: "/settings" },
];

function NavLink({
  item,
  collapsed,
  onNavigate,
}: {
  item: { icon: typeof MessageSquare; label: string; path: string };
  collapsed?: boolean;
  onNavigate?: () => void;
}) {
  const location = useLocation();
  const isActive =
    item.path === "/"
      ? location.pathname === "/" || location.pathname.startsWith("/c/")
      : location.pathname === item.path ||
        (item.path !== "/" && location.pathname.startsWith(item.path));

  return (
    <Link
      to={item.path}
      onClick={onNavigate}
      className={cn(
        "flex items-center gap-2 px-2 py-1.5 rounded text-[13px] transition-colors",
        isActive
          ? "bg-sidebar-accent text-sidebar-accent-foreground"
          : "text-sidebar-foreground hover:bg-sidebar-accent hover:text-sidebar-accent-foreground",
      )}
    >
      <item.icon className="h-4 w-4 shrink-0" />
      {!collapsed && <span>{item.label}</span>}
    </Link>
  );
}

export function SidebarContent({ collapsed = false, onNavigate }: { collapsed?: boolean; onNavigate?: () => void }) {
  const { profile, signOut } = useAuth();

  const initials = profile?.full_name
    ? profile.full_name.split(" ").map((n) => n[0]).join("").toUpperCase().slice(0, 2)
    : "U";

  return (
    <>
      <div className="flex items-center gap-2 px-3 h-11 border-b border-sidebar-border">
        <StackedLogo size={16} color="currentColor" />
        {!collapsed && (
          <span className="font-bold uppercase tracking-[0.08em] text-[14px] text-sidebar-accent-foreground">
            xsimon
          </span>
        )}
      </div>

      <nav className="flex-1 py-1.5 px-1.5 space-y-3 overflow-y-auto">
        {!collapsed && (
          <div className="px-2 text-[10px] font-semibold uppercase tracking-wider text-sidebar-foreground/50">
            Agent
          </div>
        )}
        <div className="space-y-px">
          {agentNavItems.map((item) => (
            <NavLink key={item.path} item={item} collapsed={collapsed} onNavigate={onNavigate} />
          ))}
        </div>

        {!collapsed && (
          <div className="px-2 pt-2 text-[10px] font-semibold uppercase tracking-wider text-sidebar-foreground/50">
            Triage
          </div>
        )}
        <div className="space-y-px">
          {triageNavItems.map((item) => (
            <NavLink key={item.path} item={item} collapsed={collapsed} onNavigate={onNavigate} />
          ))}
        </div>
      </nav>

      <div className="border-t border-sidebar-border p-2">
        <div className="flex items-center gap-2 px-1">
          <Avatar className="h-5 w-5">
            <AvatarFallback className="bg-sidebar-primary text-sidebar-primary-foreground text-[9px] leading-none">
              {initials}
            </AvatarFallback>
          </Avatar>
          {!collapsed && (
            <span className="text-[12px] text-sidebar-foreground truncate flex-1">
              {profile?.full_name || "User"}
            </span>
          )}
          {!collapsed && (
            <Button
              variant="ghost"
              size="icon"
              onClick={signOut}
              aria-label="Sign out"
              className="text-sidebar-foreground hover:bg-sidebar-accent h-6 w-6"
            >
              <LogOut className="h-3 w-3" aria-hidden="true" />
            </Button>
          )}
        </div>
      </div>
    </>
  );
}

export function AppSidebar() {
  return (
    <aside className="hidden md:flex flex-col bg-sidebar border-r border-sidebar-border h-dvh sticky top-0 w-52">
      <div className="flex flex-col flex-1 overflow-hidden">
        <SidebarContent />
      </div>
    </aside>
  );
}