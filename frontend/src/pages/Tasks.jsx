import { useCallback, useEffect, useState } from "react";
import { api } from "../services/api";
import ErrorBanner from "../components/ErrorBanner";

export default function Tasks() {
  const [tasks, setTasks] = useState([]);
  const [title, setTitle] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      setTasks(await api.tasks());
      setError("");
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const run = async (fn) => {
    try {
      await fn();
      await load();
    } catch (e) {
      setError(e.message);
    }
  };

  const add = (e) => {
    e.preventDefault();
    if (!title.trim()) return;
    run(async () => {
      await api.addTask(title.trim());
      setTitle("");
    });
  };

  return (
    <div className="max-w-2xl">
      <h1 className="mb-4 text-2xl font-semibold text-white">Daily Tasks</h1>
      <ErrorBanner message={error} />

      <form onSubmit={add} className="mb-4 flex gap-2">
        <input
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          maxLength={200}
          placeholder="What do you need to do?"
          className="flex-1 rounded-md border border-line bg-panel px-3 py-2 text-sm outline-none focus:border-accent"
        />
        <button className="rounded-md bg-accent px-4 py-2 text-sm font-medium text-ink hover:opacity-90">
          Add task
        </button>
      </form>

      {loading && <p className="text-slate-400">Loading…</p>}
      {!loading && tasks.length === 0 && (
        <p className="text-sm text-slate-400">No tasks yet. Add your first task above.</p>
      )}

      <ul className="space-y-2">
        {tasks.map((t) => (
          <li key={t.id} className="flex items-center gap-3 rounded-md border border-line bg-panel px-3 py-2">
            <input
              type="checkbox"
              checked={t.completed}
              onChange={() => run(() => api.updateTask(t.id, { completed: !t.completed }))}
              className="h-4 w-4 accent-sky-400"
              aria-label={`Mark "${t.title}" as ${t.completed ? "pending" : "completed"}`}
            />
            <span className={`flex-1 text-sm ${t.completed ? "text-slate-500 line-through" : ""}`}>{t.title}</span>
            <button
              onClick={() => run(() => api.deleteTask(t.id))}
              className="text-xs text-slate-400 hover:text-red-400"
            >
              Delete
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
