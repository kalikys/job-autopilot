import { Link, Navigate, Route, Routes } from "react-router-dom";
import { Briefcase } from "lucide-react";
import ApplicationPage from "./jobs/Application";
import Autopilot from "./jobs/Autopilot";
import Contacts from "./jobs/Contacts";
import Funnel from "./jobs/Funnel";
import NewApplication from "./jobs/NewApplication";
import Platforms from "./jobs/Platforms";
import Settings from "./jobs/Settings";
import { JobsNav, JobsTabs, useJobsSummary } from "./jobs/Shell";

export default function App() {
  const summary = useJobsSummary();
  return (
    <div className="flex min-h-dvh">
      <aside className="sticky top-0 hidden h-dvh w-60 shrink-0 flex-col gap-5 overflow-y-auto border-r border-line bg-panel px-3 py-5 md:flex">
        <Link to="/jobs" className="flex items-center gap-2 px-2.5 text-sm font-semibold tracking-tight">
          <Briefcase size={16} className="text-accent" />Job Autopilot
        </Link>
        <JobsNav summary={summary} />
      </aside>
      <main className="min-w-0 flex-1">
        <div className="mx-auto max-w-6xl px-4 pb-24 pt-6 md:px-8 md:pb-12 md:pt-8">
          <Routes>
            <Route path="/jobs" element={<Funnel />} />
            <Route path="/jobs/new" element={<NewApplication />} />
            <Route path="/jobs/a/:id" element={<ApplicationPage />} />
            <Route path="/jobs/contacts" element={<Contacts />} />
            <Route path="/jobs/platforms" element={<Platforms />} />
            <Route path="/jobs/autopilot" element={<Autopilot />} />
            <Route path="/jobs/settings" element={<Settings />} />
            <Route path="*" element={<Navigate to="/jobs" replace />} />
          </Routes>
        </div>
      </main>
      <nav className="fixed inset-x-0 bottom-0 z-20 flex border-t border-line bg-panel/90 pb-[env(safe-area-inset-bottom)] backdrop-blur md:hidden">
        <JobsTabs summary={summary} />
      </nav>
    </div>
  );
}
