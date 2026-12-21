const items = [
  { id: "overview", label: "Overview" },
  { id: "chat", label: "AI Assistant" },
  { id: "tasks", label: "Daily Tasks" },
  { id: "laptop", label: "Laptop Control" },
  { id: "knowledge", label: "Knowledge" },
  { id: "observability", label: "Observability" },
  { id: "schedules", label: "Schedules" },
  { id: "remote", label: "Remote" },
];

export default function Sidebar({ page, setPage, online }) {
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
              className={`rounded-md px-3 py-2 text-left text-sm transition-colors ${
                page === i.id ? "bg-accent/15 text-accent" : "text-slate-400 hover:bg-line"
              }`}
            >
              {i.label}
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