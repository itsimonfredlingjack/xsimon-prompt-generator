import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  CommandSeparator,
} from "@/components/ui/command";
import { supabase } from "@/integrations/supabase/client";
import { useAuth } from "@/contexts/AuthContext";
import { useCommandPalette } from "@/contexts/CommandPaletteContext";
import { Plus, Library, MessageSquare, LogOut, Sparkles, Server, Check, ShieldAlert, Brain, FolderOpen, Network, LayoutDashboard, Bug, BarChart3, Settings } from "lucide-react";
import { useToast } from "@/hooks/use-toast";

type Thread = { id: string; title: string };
type Skill = { id: string; name: string; enabled: boolean };
type McpServer = { id: string; name: string; enabled: boolean };

export function CommandPalette() {
  const { open, setOpen, handlers } = useCommandPalette();
  const { user, signOut } = useAuth();
  const navigate = useNavigate();
  const { toast } = useToast();

  const [threads, setThreads] = useState<Thread[]>([]);
  const [skills, setSkills] = useState<Skill[]>([]);
  const [servers, setServers] = useState<McpServer[]>([]);

  // Global Cmd/Ctrl+K
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen(!open);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, setOpen]);

  // Load data when opened
  useEffect(() => {
    if (!open || !user) return;
    (async () => {
      const [t, s, m] = await Promise.all([
        supabase.from("chat_threads").select("id,title").order("updated_at", { ascending: false }).limit(8),
        supabase.from("skills").select("id,name,enabled").order("name"),
        supabase.from("mcp_servers").select("id,name,enabled").order("name"),
      ]);
      setThreads(t.data ?? []);
      setSkills((s.data ?? []) as Skill[]);
      setServers((m.data ?? []) as McpServer[]);
    })();
  }, [open, user]);

  const run = (fn: () => void | Promise<void>) => {
    setOpen(false);
    void fn();
  };

  const toggleSkill = async (skill: Skill) => {
    const next = !skill.enabled;
    setSkills((prev) => prev.map((x) => (x.id === skill.id ? { ...x, enabled: next } : x)));
    const { error } = await supabase.from("skills").update({ enabled: next }).eq("id", skill.id);
    if (error) {
      setSkills((prev) => prev.map((x) => (x.id === skill.id ? { ...x, enabled: !next } : x)));
      toast({ title: "Could not update skill", description: error.message, variant: "destructive" });
    }
  };

  const toggleServer = async (server: McpServer) => {
    const next = !server.enabled;
    setServers((prev) => prev.map((x) => (x.id === server.id ? { ...x, enabled: next } : x)));
    const { error } = await supabase.from("mcp_servers").update({ enabled: next }).eq("id", server.id);
    if (error) {
      setServers((prev) => prev.map((x) => (x.id === server.id ? { ...x, enabled: !next } : x)));
      toast({ title: "Could not update server", description: error.message, variant: "destructive" });
    }
  };

  const createNewChat = async () => {
    if (handlers.onNewChat) return handlers.onNewChat();
    if (!user) return;
    const { data } = await supabase
      .from("chat_threads")
      .insert({ user_id: user.id, title: "New chat" })
      .select("id")
      .single();
    if (data) navigate(`/c/${data.id}`);
  };

  return (
    <CommandDialog open={open} onOpenChange={setOpen}>
      <CommandInput placeholder="Type a command or search…" />
      <CommandList>
        <CommandEmpty>No results found.</CommandEmpty>

        <CommandGroup heading="Navigation">
          <CommandItem onSelect={() => run(createNewChat)}>
            <Plus className="mr-2 h-4 w-4" />
            New chat
            <kbd className="ml-auto text-[10px] font-mono text-muted-foreground">⌘K</kbd>
          </CommandItem>
          {handlers.onOpenLibrary && (
            <CommandItem onSelect={() => run(handlers.onOpenLibrary!)}>
              <Library className="mr-2 h-4 w-4" />
              Open Library
            </CommandItem>
          )}
          <CommandItem onSelect={() => run(() => navigate("/audit"))}>
            <ShieldAlert className="mr-2 h-4 w-4" />
            Open audit log
          </CommandItem>
          <CommandItem onSelect={() => run(() => navigate("/memory"))}>
            <Brain className="mr-2 h-4 w-4" />
            Open memory
          </CommandItem>
          <CommandItem onSelect={() => run(() => navigate("/watchers"))}>
            <FolderOpen className="mr-2 h-4 w-4" />
            Storage watchers
          </CommandItem>
          <CommandItem onSelect={() => run(() => navigate("/apis"))}>
            <Network className="mr-2 h-4 w-4" />
            Custom APIs
          </CommandItem>
          <CommandItem onSelect={() => run(() => navigate("/dashboard"))}>
            <LayoutDashboard className="mr-2 h-4 w-4" />
            Dashboard
          </CommandItem>
          <CommandItem onSelect={() => run(() => navigate("/bugs"))}>
            <Bug className="mr-2 h-4 w-4" />
            All bugs
          </CommandItem>
          <CommandItem onSelect={() => run(() => navigate("/analytics"))}>
            <BarChart3 className="mr-2 h-4 w-4" />
            Analytics
          </CommandItem>
          <CommandItem onSelect={() => run(() => navigate("/settings"))}>
            <Settings className="mr-2 h-4 w-4" />
            Settings
          </CommandItem>
          <CommandItem onSelect={() => run(() => signOut())}>
            <LogOut className="mr-2 h-4 w-4" />
            Sign out
          </CommandItem>
        </CommandGroup>

        {threads.length > 0 && (
          <>
            <CommandSeparator />
            <CommandGroup heading="Jump to thread">
              {threads.map((t) => (
                <CommandItem
                  key={t.id}
                  value={`thread ${t.title} ${t.id}`}
                  onSelect={() => run(() => navigate(`/c/${t.id}`))}
                >
                  <MessageSquare className="mr-2 h-4 w-4" />
                  <span className="truncate">{t.title || "Untitled"}</span>
                </CommandItem>
              ))}
            </CommandGroup>
          </>
        )}

        {skills.length > 0 && (
          <>
            <CommandSeparator />
            <CommandGroup heading="Skills">
              {skills.map((s) => (
                <CommandItem
                  key={s.id}
                  value={`skill ${s.name}`}
                  onSelect={() => toggleSkill(s)}
                >
                  <Sparkles className="mr-2 h-4 w-4" />
                  <span className="truncate">{s.name}</span>
                  <span className="ml-auto flex items-center gap-1.5 text-[10px] font-mono uppercase text-muted-foreground">
                    {s.enabled ? <><Check className="h-3 w-3 text-chat-accent" /> On</> : "Off"}
                  </span>
                </CommandItem>
              ))}
            </CommandGroup>
          </>
        )}

        {servers.length > 0 && (
          <>
            <CommandSeparator />
            <CommandGroup heading="MCP servers">
              {servers.map((s) => (
                <CommandItem
                  key={s.id}
                  value={`mcp ${s.name}`}
                  onSelect={() => toggleServer(s)}
                >
                  <Server className="mr-2 h-4 w-4" />
                  <span className="truncate">{s.name}</span>
                  <span className="ml-auto flex items-center gap-1.5 text-[10px] font-mono uppercase text-muted-foreground">
                    {s.enabled ? <><Check className="h-3 w-3 text-chat-accent" /> On</> : "Off"}
                  </span>
                </CommandItem>
              ))}
            </CommandGroup>
          </>
        )}
      </CommandList>
    </CommandDialog>
  );
}
