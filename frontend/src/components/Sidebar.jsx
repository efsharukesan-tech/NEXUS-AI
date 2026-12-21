const items = [
  { id: "overview", label: "Overview" },
  { id: "chat", label: "AI Assistant" },
  { id: "tasks", label: "Daily Tasks" },
  { id: "reminders", label: "Reminders" },
  { id: "inbox", label: "Inbox" },
  { id: "laptop", label: "Laptop Control" },
  { id: "knowledge", label: "Knowledge" },
  { id: "observability", label: "Observability" },
  { id: "schedules", label: "Schedules" },
  { id: "alerts", label: "Alerts" },
  { id: "remote", label: "Remote" },
  { id: "organizer", label: "Organizer" },
];

export default function Sidebar({ page, setPage, online, alertCount = 0, reminderCount = 0 }) {
  return (
    <aside className="border-b border-line bg-panel md:w-60 md:shrink-0 md:border-b-0 md:border-r">
      <div className="flex items-center justify-between px-4 py-3 md:flex-col md:items-start md:gap-6 md:p-5 md:sticky md:top-0">
        <div className="text-xl font-semibold tracking-wide text-white">
          NEXUS <span className="text-accent">AI</span>
        </div>
        <nav className="flex gap-1 md:w-full md:flex-col">
          {items.map((i) => (
            <button
              key={i.id}
              onClick={() => setPage(i.id)}
              className={`flex items-center justify-between rounded-md px-3 py-2 text-left text-sm transition-colors ${
                page === i.id ? "bg-accent/15 text-accent" : "text-slate-400 hover:bg-line"
              }`}
            >
              <span>{i.label}</span>
              {i.id === "alerts" && alertCount > 0 && (
                <span className="ml-2 rounded-full bg-red-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-red-300">
                  {alertCount}
                </span>
              )}
              {i.id === "reminders" && reminderCount > 0 && (
                <span className="ml-2 rounded-full bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-amber-300">
                  {reminderCount}
                </span>
              )}
            </button>
          ))}
        </nav>
        <div className="hidden items-center gap-2 text-xs text-slate-400 md:flex">
          <span className={`h-2 w-2 rounded-full ${online ? "bg-emerald-400" : "bg-red-500"}`} />
          {online ? "Backend online" : "Backend offline"}
        </div>
      </div>
    </aside>
  );
}