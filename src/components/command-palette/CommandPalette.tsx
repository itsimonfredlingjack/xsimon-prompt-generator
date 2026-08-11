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
import { api } from "@/lib/api";
import { useAuth } from "@/contexts/AuthContext";
import { useCommandPalette } from "@/contexts/CommandPaletteContext";
import { FolderOpen, Library, MessageSquare, LogOut, Settings } from "lucide-react";

type PromptRow = { id: string; title: string; tags?: string[] };

export function CommandPalette() {
  const { open, setOpen, handlers } = useCommandPalette();
  const { user, signOut } = useAuth();
  const navigate = useNavigate();

  const [prompts, setPrompts] = useState<PromptRow[]>([]);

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

  useEffect(() => {
    if (!open || !user) return;
    (async () => {
      try {
        const rows = await api.get<PromptRow[]>("prompts", {
          order: "updated_at.desc",
          limit: "12",
        });
        setPrompts(rows ?? []);
      } catch {
        setPrompts([]);
      }
    })();
  }, [open, user]);

  const run = (fn: () => void | Promise<void>) => {
    setOpen(false);
    void fn();
  };

  return (
    <CommandDialog open={open} onOpenChange={setOpen}>
      <CommandInput placeholder="Type a command or search…" />
      <CommandList>
        <CommandEmpty>No results found.</CommandEmpty>

        <CommandGroup heading="Navigation">
          <CommandItem onSelect={() => run(() => navigate("/"))}>
            <MessageSquare className="mr-2 h-4 w-4" />
            Prompt Builder
          </CommandItem>
          {handlers.onOpenLibrary && (
            <CommandItem onSelect={() => run(handlers.onOpenLibrary!)}>
              <Library className="mr-2 h-4 w-4" />
              Open Library
            </CommandItem>
          )}
          <CommandItem onSelect={() => run(() => navigate("/settings"))}>
            <Settings className="mr-2 h-4 w-4" />
            Settings
          </CommandItem>
          <CommandItem onSelect={() => run(() => signOut())}>
            <LogOut className="mr-2 h-4 w-4" />
            Sign out
          </CommandItem>
        </CommandGroup>

        {prompts.length > 0 && (
          <>
            <CommandSeparator />
            <CommandGroup heading="Recent prompts">
              {prompts.map((p) => (
                <CommandItem
                  key={p.id}
                  value={`prompt ${p.title} ${(p.tags ?? []).join(" ")}`}
                  onSelect={() =>
                    run(() => {
                      navigate("/");
                      handlers.onOpenLibrary?.();
                    })
                  }
                >
                  <FolderOpen className="mr-2 h-4 w-4" />
                  <span className="truncate">{p.title || "Untitled"}</span>
                </CommandItem>
              ))}
            </CommandGroup>
          </>
        )}
      </CommandList>
    </CommandDialog>
  );
}
