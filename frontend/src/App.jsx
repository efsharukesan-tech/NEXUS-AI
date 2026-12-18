import { useEffect, useState } from "react";
import Sidebar from "./components/Sidebar";
import Overview from "./pages/Overview";
import Chat from "./pages/AIAgentChat";
import Tasks from "./pages/Tasks";
import LaptopControl from "./pages/LaptopControl";
import Knowledge from "./pages/Knowledge";
import Observability from "./pages/Observability";
import { api } from "./services/api";

export default function App() {
  const [page, setPage] = useState("overview");
  const [online, setOnline] = useState(false);

  useEffect(() => {
    const check = () =>
      api.health().then(() => setOnline(true)).catch(() => setOnline(false));
    check();
    const t = setInterval(check, 5000);
    return () => clearInterval(t);
  }, []);

  return (
    <div className="flex min-h-screen flex-col md:flex-row">
      <Sidebar page={page} setPage={setPage} online={online} />
      <main className="flex-1 p-4 md:p-8">
        {page === "overview" && <Overview />}
        {page === "chat" && <Chat />}
        {page === "tasks" && <Tasks />}
        {page === "laptop" && <LaptopControl />}
        {page === "knowledge" && <Knowledge />}
        {page === "observability" && <Observability />}
      </main>
    </div>
  );
}
