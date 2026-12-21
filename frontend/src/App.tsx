import { BrowserRouter, Link, Route, Routes } from "react-router-dom";
import { Shield } from "lucide-react";
import { HomePage } from "./pages/HomePage";

function AdminPlaceholderPage() {
  return (
    <main className="flex min-h-screen items-center justify-center bg-slate-950 p-6 text-slate-100">
      <div className="max-w-md space-y-4 rounded-xl border border-slate-800 bg-slate-900 p-6 text-center">
        <Shield className="mx-auto h-10 w-10 text-emerald-400" aria-hidden="true" />
        <h1 className="text-xl font-bold text-white">Admin Dashboard</h1>
        <p className="text-sm text-slate-400">
          Admin login, channel health, broadcast history, and manual Broadcast Now arrive in Slices
          4 and 5.
        </p>
        <Link
          to="/"
          className="inline-flex rounded-lg bg-emerald-500 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-emerald-400 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300"
        >
          Back to portal
        </Link>
      </div>
    </main>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<HomePage />} />
        <Route path="/admin/*" element={<AdminPlaceholderPage />} />
        <Route path="*" element={<HomePage />} />
      </Routes>
    </BrowserRouter>
  );
}
