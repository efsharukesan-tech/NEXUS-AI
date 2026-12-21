import { useEffect, useState } from "react";
import Sidebar from "./components/Sidebar";
import Overview from "./pages/Overview";
import Chat from "./pages/AIAgentChat";
import Tasks from "./pages/Tasks";
import Reminders from "./pages/Reminders";
import Inbox from "./pages/Inbox";
import LaptopControl from "./pages/LaptopControl";
import Knowledge from "./pages/Knowledge";
import Observability from "./pages/Observability";
import Schedules from "./pages/Schedules";
import Alerts from "./pages/Alerts";
import Remote from "./pages/Remote";
import Organizer from "./pages/Organizer";
import MobileCompanion from "./pages/MobileCompanion";
import { api } from "./services/api";

function isMobileRoute() {
  if (typeof window === "undefined") return false;
  const path = window.location.pathname.replace(/\/+$/, "");
  if (path === "/mobile") return true;
  const params = new URLSearchParams(window.location.search);
  return params.get("mode") === "mobile";
}

export default function App() {
  const [mobile] = useState(isMobileRoute);
  const [page, setPage] = useState("overview");
  const [online, setOnline] = useState(false);
  const [alertCount, setAlertCount] = useState(0);
  const [reminderCount, setReminderCount] = useState(0);

  useEffect(() => {
    if (mobile) return undefined;
    const check = () => {
      api.health().then(() => setOnline(true)).catch(() => setOnline(false));
      api
        .alertEvents({ unacknowledgedOnly: true, limit: 1 })
        .then((res) => setAlertCount(res.unacknowledged_count || 0))
        .catch(() => {});
      api
        .reminders({ includeDone: false })
        .then((res) => setReminderCount(res.due_count || 0))
        .catch(() => {});
    };
    check();
    const t = setInterval(check, 10000);
    return () => clearInterval(t);
  }, [mobile]);

  if (mobile) {
    return <MobileCompanion />;
  }

  return (
    <div className="flex min-h-screen flex-col md:flex-row">
      <Sidebar
        page={page}
        setPage={setPage}
        online={online}
        alertCount={alertCount}
        reminderCount={reminderCount}
      />
      <main className="flex-1 p-4 md:p-8">
        {page === "overview" && <Overview />}
        {page === "chat" && <Chat />}
        {page === "tasks" && <Tasks />}
        {page === "reminders" && <Reminders onCountChange={setReminderCount} />}
        {page === "inbox" && <Inbox />}
        {page === "laptop" && <LaptopControl />}
        {page === "knowledge" && <Knowledge />}
        {page === "observability" && <Observability />}
        {page === "schedules" && <Schedules />}
        {page === "alerts" && <Alerts onCountChange={setAlertCount} />}
        {page === "remote" && <Remote />}
        {page === "organizer" && <Organizer />}
      </main>
    </div>
  );
}
