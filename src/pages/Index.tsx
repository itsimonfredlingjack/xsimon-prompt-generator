import { useEffect } from "react";
import { useNavigate } from "react-router-dom";
import { Loader2 } from "lucide-react";
import { api } from "@/lib/api";
import { useAuth } from "@/contexts/AuthContext";
import type { ChatThread } from "@/lib/api";

export default function Index() {
  const { user, loading } = useAuth();
  const navigate = useNavigate();

  useEffect(() => {
    if (loading) return;
    if (!user) return;
    (async () => {
      try {
        const threads = await api.get<ChatThread[]>("chat_threads", {
          order: "updated_at.desc",
          limit: 1,
        });
        if (threads?.length) {
          navigate(`/c/${threads[0].id}`, { replace: true });
          return;
        }
        const created = await api.post<ChatThread>("chat_threads", { title: "New chat" });
        if (created?.id) navigate(`/c/${created.id}`, { replace: true });
      } catch {
        /* ProtectedRoute already surfaces backend errors */
      }
    })();
  }, [user, loading, navigate]);

  return (
    <div className="flex min-h-screen items-center justify-center bg-chat-bg">
      <Loader2 className="w-5 h-5 animate-spin text-chat-muted" />
    </div>
  );
}
