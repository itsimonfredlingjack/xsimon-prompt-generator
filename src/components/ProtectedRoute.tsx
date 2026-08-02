import { useAuth } from "@/contexts/AuthContext";
import { Loader2 } from "lucide-react";

export function ProtectedRoute({ children }: { children: React.ReactNode }) {
  const { user, loading, backendError, refreshAuth } = useAuth();

  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background">
        <Loader2 className="h-8 w-8 animate-spin text-primary" />
      </div>
    );
  }

  if (!user) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-chat-bg text-chat-text px-6">
        <div className="max-w-md w-full space-y-4 text-center">
          <div className="w-10 h-10 mx-auto bg-chat-accent rounded-md flex items-center justify-center">
            <span className="text-sm font-bold text-black">XS</span>
          </div>
          <h1 className="text-lg font-semibold">Backend unavailable</h1>
          <p className="text-sm text-zinc-400 leading-relaxed">
            {backendError ||
              "Cannot connect to the local Ubuntu backend. Start the backend, open the SSH tunnel, and ensure the device credential is installed."}
          </p>
          <button
            type="button"
            onClick={() => void refreshAuth()}
            className="px-4 py-2 text-sm rounded-lg bg-chat-accent text-black font-medium hover:opacity-90"
          >
            Retry connection
          </button>
        </div>
      </div>
    );
  }

  return <>{children}</>;
}
