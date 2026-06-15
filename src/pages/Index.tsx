import { useEffect } from "react";
import { useNavigate } from "react-router-dom";
import { Loader2 } from "lucide-react";
import { supabase } from "@/integrations/supabase/client";
import { useAuth } from "@/contexts/AuthContext";

export default function Index() {
  const { user, loading } = useAuth();
  const navigate = useNavigate();

  useEffect(() => {
    if (loading) return;
    if (!user) {
      navigate("/auth", { replace: true });
      return;
    }
    (async () => {
      const { data: existing } = await supabase
        .from("chat_threads")
        .select("id")
        .order("updated_at", { ascending: false })
        .limit(1)
        .maybeSingle();
      if (existing) {
        navigate(`/c/${existing.id}`, { replace: true });
        return;
      }
      const { data: created } = await supabase
        .from("chat_threads")
        .insert({ user_id: user.id, title: "New chat" })
        .select("id")
        .single();
      if (created) navigate(`/c/${created.id}`, { replace: true });
    })();
  }, [user, loading, navigate]);

  return (
    <div className="flex min-h-screen items-center justify-center bg-chat-bg">
      <Loader2 className="w-5 h-5 animate-spin text-chat-muted" />
    </div>
  );
}
