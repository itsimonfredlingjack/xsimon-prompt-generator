import { createContext, useCallback, useContext, useState, type ReactNode } from "react";

type Handlers = {
  onNewChat?: () => void | Promise<void>;
  onOpenLibrary?: () => void;
  onFocusComposer?: () => void;
};

type Ctx = {
  open: boolean;
  setOpen: (o: boolean) => void;
  toggle: () => void;
  handlers: Handlers;
  registerHandlers: (h: Handlers) => () => void;
};

const CommandPaletteContext = createContext<Ctx | null>(null);

export function CommandPaletteProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const [handlers, setHandlers] = useState<Handlers>({});

  const registerHandlers = useCallback((h: Handlers) => {
    setHandlers((prev) => ({ ...prev, ...h }));
    return () => {
      setHandlers((prev) => {
        const next = { ...prev };
        for (const k of Object.keys(h) as (keyof Handlers)[]) {
          if (next[k] === h[k]) delete next[k];
        }
        return next;
      });
    };
  }, []);

  const toggle = useCallback(() => setOpen((o) => !o), []);

  return (
    <CommandPaletteContext.Provider value={{ open, setOpen, toggle, handlers, registerHandlers }}>
      {children}
    </CommandPaletteContext.Provider>
  );
}

export function useCommandPalette() {
  const ctx = useContext(CommandPaletteContext);
  if (!ctx) throw new Error("useCommandPalette must be used within CommandPaletteProvider");
  return ctx;
}
