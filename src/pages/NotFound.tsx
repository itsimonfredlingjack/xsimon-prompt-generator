import { useLocation, Link } from "react-router-dom";
import { useEffect } from "react";

const NotFound = () => {
  const location = useLocation();

  useEffect(() => {
    console.error("404:", location.pathname);
  }, [location.pathname]);

  return (
    <main className="flex min-h-dvh items-center justify-center bg-chat-bg text-chat-text">
      <div className="text-center space-y-4">
        <div className="text-[10px] font-mono uppercase tracking-widest text-chat-accent">Error 404</div>
        <h1 className="text-3xl font-semibold tracking-tight">Route not found</h1>
        <p className="text-sm text-zinc-500 font-mono">{location.pathname}</p>
        <Link to="/" className="inline-block text-sm text-chat-accent hover:underline">
          → Back to xsimon Prompt Generator
        </Link>
      </div>
    </main>
  );
};

export default NotFound;
